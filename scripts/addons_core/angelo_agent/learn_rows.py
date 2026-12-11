# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a how-to card shows in the transcript (learn mode): under a typed step that happened, when it is open.

Learn is the person's choice, per chat: **with Teach me as you work off (the default) no card shows anywhere** and an
opened step shows exactly what it showed before learn existed. ``chat_blocks.build`` calls ``begin`` once per draw of
the transcript, which reads the option from memory and needs no Blender (``learn_option.teaching_now``); while it is
off, ``under`` returns the row untouched before anything else of learn runs (no ``has_card``, no resolver, no layout),
and ``draw_under`` finds no card to draw. Nothing here is a timer or a handler, and no model reads any of it.

With it on, ``chat_rows`` asks ``under`` while it builds a step's row and ``draw_under`` while it draws one. A step has
a card when it is a typed edit (``learn_cards.has_card``) that **happened** (its chip reads Done): a planned,
declined, failed or previewed step did nothing to learn from. The card is open when the step belongs to the chat's
latest request (those steps are kept out of a folded work group with ``_attached``, and clicking the Learn card header
or step row toggles collapse cleanly without opening raw JSON details or dropping ``_attached``) or when the person
opened an earlier step.

Resolved cards and layouts are kept in bounded LRU caches (``MAX_CARDS = 256``, ``learn_card_draw.MAX_PLANS = 256``),
so chats with 35–100+ open cards never thrash on redraw.
"""

from collections import OrderedDict
import sys
import time

from . import learn_card_draw, learn_cards, learn_option
from .ui_text import iface_, n_

GAP = 10               # Under a card, before the step's details or the next row.
MAX_OPENED = 512       # The steps remembered in each of the two sets below (their ids only).
MAX_CARDS = 256        # Bounded LRU cache for resolved cards (exceeds chat_history.PAGE_SIZE = 160).
FRESH_S = 10.0         # Gentle expiry; at most one expired card refreshes per frame to avoid main-thread stalls.
_MAX_REFRESH_FRAME = 1
_opened = set()        # The steps whose card the person opened and saw drawn, this session.
_kept_open = set()     # The steps whose card the chat's option kept open and drew, this session.
RESERVED = 18          # Room for a step drawn inside an open work group (chat_rows.INDENT).
_latest = (None, 0, frozenset())   # (id of the chat's rows, how many, the ids of the latest request's rows).
_on = False            # Teach me as you work for the chat on screen, as ``begin`` read it for this draw.
_controller = None     # The chat ``begin`` was given for this draw.
_state = None          # Canvas state dict for this draw, if supplied.
_collapsed = ()        # Identities whose Learn card is collapsed in this view.
_cards = OrderedDict()   # (id(message), locale, keyconfig) -> (message, built_at, steps).
_env = ("", "")          # (locale, keyconfig_name) sampled once per draw frame.
_refreshed = 0           # Expired cards refreshed in this draw frame.
_resolver_seen = False   # Whether learn_resolver._cards held entries on our last resolve (detects forget()).
_SKIP_REQUESTS = frozenset({"angelo_event", "angelo_goal", "native_preview_accept"})

TIP_COLLAPSE = n_("Collapse how-to card")
TIP_EXPAND = n_("Expand how-to card")


def _sample_env():
    """Read Blender's active locale and keyconfig once per draw frame; bpy-free in host tests."""
    bpy = sys.modules.get("bpy")
    if bpy is None:
        return "", ""
    try:
        locale = bpy.app.translations.locale
        keyconfig = bpy.context.window_manager.keyconfigs.active
        return locale or "", keyconfig.name if keyconfig else ""
    except Exception:   # noqa: BLE001 - headless / stand-in bpy without translations or window_manager.
        return "", ""


def _card_width(width, reserve):
    """Card width matching the details well when ungrouped and never clipping past the chat's right margin."""
    room = max(40, width - 40 - reserve)
    return min(max(120, room), max(40, width - 32 - reserve))


def _teaching_enabled(controller):
    """Whether Watch & Learn cards are enabled for ``controller`` (memory only, bpy-free)."""
    if controller is None:
        return False
    mode_fn = getattr(learn_option, "mode", None)
    if callable(mode_fn):
        return mode_fn(controller) == getattr(learn_option, "MODE_WATCH", "WATCH")
    chat_id = controller.state.get("id", "")
    return learn_option.teaching_now(chat_id)


def begin(controller, state=None):
    """Read Teach me as you work once for this draw of the transcript (``learn_option``: memory only, and no
    Blender, so the transcript's draw stays importable where Blender is not). Off: no card this draw."""
    global _on, _controller, _state, _collapsed, _env, _refreshed
    _controller = controller
    _state = state if isinstance(state, dict) else None
    _refreshed = 0
    _on = _teaching_enabled(controller)
    if _state is not None:
        _state["learn_taught"] = set()
    if _on:
        _collapsed = _state.get("learn_collapsed", ()) if _state is not None else ()
        _env = _sample_env()
    else:
        _collapsed = ()
    return _on


def _latest_request(messages):
    """The ids of the rows after the person's last message. Kept until a row is added."""
    global _latest
    if _latest[0] == id(messages) and _latest[1] == len(messages):
        return _latest[2]
    found = set()
    for message in reversed(messages):
        if message.get("role") == "user" and message.get("request_kind") not in _SKIP_REQUESTS:
            break
        found.add(id(message))
    _latest = (id(messages), len(messages), frozenset(found))
    return _latest[2]


def taught(message):
    """Whether ``message`` is a row of the latest request of a chat with Teach me as you work on."""
    if not _on or _controller is None:
        return False
    return id(message) in _latest_request(_controller.state["messages"])


def _resolve_card(message, learn_resolver):
    """Bounded LRU cache (``MAX_CARDS = 256``) around ``learn_resolver.card`` to prevent 35+ card thrashing."""
    global _resolver_seen, _refreshed
    resolver_cards = getattr(learn_resolver, "_cards", None)
    if _resolver_seen and isinstance(resolver_cards, dict) and not resolver_cards:
        _cards.clear()   # learn_resolver.forget() ran (e.g. language or keymap reset): drop cached cards too.
        _resolver_seen = False
    locale, keyconfig = _env
    key = (id(message), locale, keyconfig)
    now = time.monotonic()
    kept = _cards.get(key)
    if kept is not None and kept[0] is message:
        if now - kept[1] < FRESH_S or _refreshed >= _MAX_REFRESH_FRAME:
            _cards.move_to_end(key)
            return kept[2]
        _refreshed += 1
    from . import chat_guard
    steps = chat_guard.call("A step's how-to card", learn_resolver.card, message, default=())
    if isinstance(resolver_cards, dict) and resolver_cards:
        _resolver_seen = True
    _cards[key] = (message, now, steps)
    _cards.move_to_end(key)
    while len(_cards) > MAX_CARDS:
        _cards.popitem(last=False)
    return steps


def block(message, role, identity, expanded, width, size, line_height, *, collapsed=None):
    """``(height, items, kept open)`` of the card under a step's row, or None when it shows none. ``kept open``: the
    step belongs to the latest request (never folded into a work group). None whenever Teach me as you work is off."""
    if not _on or role != "activity" or not learn_cards.has_card(message):
        return None
    is_taught = taught(message)
    opened = identity in expanded
    if not opened and not is_taught:
        return None
    from . import activity_text, chat_view, learn_resolver
    from .chat_titles import happened
    if not happened(message) or activity_text.step_status(message) not in activity_text.FINISHED:   # Not a preview.
        return None
    steps = _resolve_card(message, learn_resolver)
    if not steps:
        return None
    if is_taught and _state is not None:
        _state.setdefault("learn_taught", set()).add(identity)
    collapsed_set = _collapsed if collapsed is None else collapsed
    is_collapsed = identity in collapsed_set
    card_w = _card_width(width, 0 if is_taught else RESERVED)

    def wrap(value, room, text_size):
        return [line.rstrip() for line, _ in chat_view.wrap(value, room, text_size, chat_view._font)]

    height, items = learn_card_draw.plan(
        steps, card_w, size, line_height, chat_view.measure, wrap,
        scale=getattr(chat_view, "_scale", None), font=getattr(chat_view, "_font", None), collapsed=is_collapsed,
    )
    return height, items, is_taught


def under(message, role, identity, expanded, width, size, line_height, below, *, collapsed=None):
    """``(message, below)`` for ``chat_rows.activity_block``: the row's message carrying its card's layout, and the
    height under the row with the card's added. A latest-request card always keeps ``_attached`` so a work group
    never folds it away, even when collapsed or clicked. Unchanged when off."""
    if not _on:
        return message, below
    found = block(message, role, identity, expanded, width, size, line_height) if collapsed is None else \
        block(message, role, identity, expanded, width, size, line_height, collapsed=collapsed)
    if found is None:
        return message, below
    height, items, is_taught = found
    collapsed_set = _collapsed if collapsed is None else collapsed
    is_collapsed = identity in collapsed_set
    card_w = _card_width(width, 0 if is_taught else RESERVED)
    marks = {"_attached": True} if is_taught else {"_learn_opened": True}
    if is_taught and identity in expanded:
        marks["_learn_opened"] = True
    return dict(message, _learn=items, _learn_height=height, _learn_width=card_w, _learn_collapsed=is_collapsed,
                _learn_identity=identity, _learn_line_height=line_height, **marks), below + height + GAP


def draw_under(view, message, x, top, width, state, indent=0):
    """Draw the card ``under`` laid out for ``message`` with its top left corner at (``x``, ``top``). Returns the
    height it takes under the row with its gap (0 when the step shows none), for what is drawn below it."""
    if not message.get("_learn_height"):
        return 0
    height, items = message["_learn_height"], message["_learn"]
    collapsed = bool(message.get("_learn_collapsed"))
    if not collapsed:
        seen = _opened if message.get("_learn_opened") else _kept_open
        if len(seen) < MAX_OPENED:
            seen.add(message.get("call_id"))
    default_w = _card_width(width, indent) if "_learn_width" in message else max(120, width - 40 - RESERVED)
    wide = min(message.get("_learn_width", default_w), max(40, width - x - 16)) if "_learn_width" in message else default_w
    learn_card_draw.draw(view, items, x, top, wide, height)
    identity = message.get("_learn_identity") or message.get("call_id")
    if isinstance(state.get("hits"), list) and identity is not None:
        header_h = learn_card_draw.header_height(items, message.get("_learn_line_height", 20), height)
        state["hits"].append(((x, top - header_h, wide, header_h), "learn_toggle", identity))
        from . import canvas_controls
        canvas_controls.label(state, "learn_toggle", identity, iface_(TIP_EXPAND if collapsed else TIP_COLLAPSE))
    drawn = state.setdefault("learn_drawn", {})
    if len(drawn) > 128:
        drawn.clear()
    drawn[message.get("call_id")] = {"rect": (x, top - height, wide, height),
                                     "collapsed": collapsed,
                                     "texts": [item[3] if item[0] == "text" else item[5] for item in items
                                               if item[0] in ("text", "cap", "pill")],
                                     "caps": [item[5] for item in items if item[0] == "cap"]}
    return height + GAP


def opened():
    """How many steps' cards the person has opened themselves and seen drawn this session (not those the chat's
    option keeps open). For a lesson's own check that a card was opened; nothing else reads it."""
    return len(_opened)


def kept_open():
    """How many steps' cards Teach me as you work has kept open and drawn this session. For a lesson's own check
    that the option showed a card; nothing else reads it."""
    return len(_kept_open)


def forget():
    global _latest, _on, _controller, _state, _collapsed, _env, _refreshed, _resolver_seen
    _latest, _on, _controller, _state, _collapsed = (None, 0, frozenset()), False, None, None, ()
    _env, _refreshed, _resolver_seen = ("", ""), 0, False
    _cards.clear()
    _opened.clear()
    _kept_open.clear()
