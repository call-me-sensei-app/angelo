# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Conversations popover: the chat header's title opens it on the chat canvas (popover kind ``"conversations"``;
``chat_view`` owns opening, outside clicks and its generic Esc, as for the + menu).

Search (typing always goes to the field; title and requests, ``conversation_search``), New chat, every chat with its
title and when it was last used, its state while it works or waits, and on the row under the pointer or the keyboard
its Rename and Delete buttons. Rename edits the title in place (Return saves, Esc cancels, an empty name brings the
automatic title back). Delete asks first, in the row, naming the chat; a deleted chat shows Undo at the top and is
listed under Recently Deleted (the footer link) with Restore. A refusal (a chat still working...) is said in the same
banner. Keys: Up/Down/Home/End move, Return opens (or answers the question), F2 renames, Delete (forward delete, with an
empty search) asks to delete, Esc steps back (the question, the rename, the search, the page) and then closes.
Geometry: ``conversations_layout``; actions: ``conversations_ui``.
"""

import contextlib

from . import canvas_rtl, composer_keys, conversations_layout as layout, ui_tokens
from . import scissor_rect
from .ui_kit_field import FieldState, field_key
from .ui_text import iface_, join, n_, plural_

SEARCH = n_("Search chats")
NEW = n_("New chat")
UNDO = n_("Undo")
DELETED = n_("Deleted “{title}”.")
DELETED_PAGE = n_("Recently Deleted")
DELETED_LINK = n_("Recently Deleted ({count})")
DELETED_ON = n_("Deleted {date}")
RESTORE = n_("Restore")
QUESTION = n_("Delete “{title}”?")
CANCEL = n_("Cancel")
DELETE = n_("Delete")
RENAME_HINT = n_("Return saves. Leave it empty to use the automatic title.")
WORKING = n_("Working")
WAITING = n_("Approval needed")
BACK = n_("Back")
PREFIX = "popup_conversations_"
BANNER_LINE_HEIGHT = 16


def open_popover(context):
    """Open the popover in the chat ``context`` shows (or the window's first chat). False when there is none."""
    import bpy
    from . import chat_view, console, live_windows
    area = context.area if context.area and console.is_chat(context.area) else next(
        (a for a in live_windows.areas(context.window) if console.is_chat(a)), None) if context.window else None
    if area is None:
        return False
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    with context.temp_override(window=context.window, area=area, region=region):
        if not chat_view.show_popover(bpy.context, "conversations"):
            return False
    _start(chat_view._views[area.session_uid]["popover"])
    return True


def _start(popup):
    import bpy
    from . import conversations, conversations_delete as rules, ui
    rules.settle(ui)
    rules.search_index(ui).forget(None)   # Checked again (one stat per chat) at the first search.
    popup.update(conversations=True, search=FieldState(editing=True), rename=None, confirm=None, banner=None,
                 page="list", cursor=None, keyboard=False, scroll=0, hover=None,
                 scope="file" if bpy.data.filepath else "all",
                 deleted=conversations.entries(ui.state_directory()))


def _hit(view, state, rect, action, value, width, height, clip=None):
    from .chat_hit_testing import clip_rect
    visible = clip_rect(rect, clip) if clip else rect
    visible = clip_rect(visible, (0, 0, width, height)) if visible else None
    if visible:
        state["popup_hits"].append((visible, PREFIX + action, value))


def _lit(popup, action, value):
    return popup.get("hover") == (PREFIX + action, value)


def draw(view, state, controller, width, height):
    """Everything clipped to the popup, its list to its own area; the caller's scissor put back after
    (``scissor_rect``), so no popup rectangle is left for the chat's next draw."""
    with scissor_rect.scope() as clipping:
        _draw(view, state, controller, width, height, clipping)


def _matches(ui, popup, records):
    from . import conversations_delete as rules
    query = popup["search"].text
    if not query.strip() or popup["page"] == "deleted":
        return None
    index = rules.search_index(ui)
    if not index.refresh([record["id"] for record in records]):
        _keep_drawing()   # Older chats are still being read: matched by title until then.
    return index.search(records, query, layout.shown_title)


def _draw(view, state, controller, width, height, clipping):
    import bpy
    from . import ui
    popup = state["popover"]
    if not popup.get("conversations"):
        _start(popup)
    records = ui._sessions.ordered()
    found = layout.rows(records, _matches(ui, popup, records), popup, popup["deleted"],
                        scope=popup.get("scope", "all"), document=bpy.data.filepath)
    if popup.get("rows_for") != [row["id"] for row in found]:
        popup["rows_for"] = [row["id"] for row in found]
        stops = layout.stops(found)
        popup["cursor"] = stops[0] if stops and popup["search"].text.strip() else popup.get("cursor")
    popup["rows"] = found
    page = popup["page"]
    banner_rows = _banner_rows(view, popup.get("banner"), width)
    banner_height = max(layout.BANNER, 12 + BANNER_LINE_HEIGHT * len(banner_rows)) if banner_rows else 0
    geometry = layout.place(found, width, height, banner_height=banner_height, header=page == "deleted",
                            footer=page != "deleted" and bool(popup["deleted"]), scroll=popup.get("scroll", 0))
    popup["scroll"], popup["layout"] = geometry["scroll"], geometry
    popup["esc_back"] = bool(popup["search"].text or page == "deleted" or popup.get("rename") or popup.get("confirm"))
    x, y, w, h = state["popup_rect"] = geometry["rect"]
    clipping.narrow(*view._scissor(x, y, w, h))
    view.shape(x, y, w, h, ui_tokens.HIGHLIGHT, 15)
    view.shape(x + 1, y + 1, w - 2, h - 2, ui_tokens.MENU, 14)
    _field(view, geometry["search"], popup["search"], iface_(SEARCH), not popup.get("rename"))
    _hit(view, state, geometry["search"], "search", None, width, height)
    if geometry.get("banner"):
        _banner(view, state, popup, geometry["banner"], banner_rows, width, height)
    if geometry.get("header"):
        _header(view, state, popup, geometry["header"], width, height)
    lx, ly, lw, lh = clip = geometry["list_rect"]
    with scissor_rect.clip(*view._scissor(lx, ly, lw, lh)):
        for index, (row, rect) in enumerate(zip(found, geometry["rows"])):
            if rect[1] + rect[3] > ly and rect[1] < ly + lh:
                hits_at = len(state["popup_hits"])
                try:
                    _row(view, state, popup, controller, index, row, rect, clip, width, height)
                except Exception:   # A failed row must not hide every other chat or leave partial controls live.
                    del state["popup_hits"][hits_at:]
                    import traceback
                    traceback.print_exc()
    if geometry["max_scroll"]:
        content = lh + geometry["max_scroll"]
        thumb = max(22, lh * lh / content)
        view.shape(lx + lw + 1, ly + lh - thumb - (lh - thumb) * geometry["scroll"] / geometry["max_scroll"], 2,
                   thumb, ui_tokens.MUTED, 1)
    if geometry.get("footer"):
        fx, fy, fw, fh = geometry["footer"]
        view.shape(x + 1, fy + fh + 2, w - 2, 1, ui_tokens.HIGHLIGHT)
        if _lit(popup, "deleted_page", None):
            view.shape(fx, fy, fw, fh, ui_tokens.HIGHLIGHT, 8)
        label = iface_(DELETED_LINK, count=len(popup["deleted"]))
        view.text(view.elide(label, fw - 24, 12), fx + 10, fy + 9, 12, ui_tokens.MUTED)
        _hit(view, state, geometry["footer"], "deleted_page", None, width, height)


def _field(view, rect, fs, placeholder, focused):
    """A one-line field as the + menu's search draws it: typed text reads left to right in every language."""
    sx, sy, sw, sh = rect
    view.shape(sx, sy, sw, sh, ui_tokens.TEAL if focused and fs.text else ui_tokens.HIGHLIGHT, 9)
    view.shape(sx + 1, sy + 1, sw - 2, sh - 2, ui_tokens.CANVAS, 8)
    if not fs.text:
        view.text(view.elide(placeholder, sw - 24, 12.5), sx + 12, sy + sh / 2 - 4.5, 12.5, ui_tokens.MUTED)
    # Clipped in canvas units first (mirrored with the canvas), then typed text drawn left to right in plain pixels.
    with _clip(view, (sx + 2, sy, sw - 4, sh)), canvas_rtl.upright(sx + 12, sw - 24) as tx, canvas_rtl.unmirrored():
        caret = view.measure(fs.text[:fs.caret()], 12.5, shaped=False) if fs.text else 0
        offset = max(0, caret - (sw - 28))   # A long name scrolls so its caret stays in view.
        if fs.text:
            view.text(fs.text, tx - offset, sy + sh / 2 - 4.5, 12.5, ui_tokens.TEXT, shaped=False)
        if focused:
            view.shape(tx - offset + caret + 1, sy + 7, 1.5, sh - 14, ui_tokens.TEAL)


@contextlib.contextmanager
def _clip(view, rect):
    """Scissor to ``rect`` (canvas layout units) inside the scissor already set, an empty one included (a rename row
    scrolled off draws nothing, never a pixel strip), then put that one back (``scissor_rect``)."""
    with scissor_rect.clip(*view._scissor(*rect)):
        yield


def _button(view, state, popup, rect, action, value, label, width, height, clip=None, fill=None, ink=None):
    lit = _lit(popup, action, value) or _focused(popup, action, value)
    view.shape(*rect, (ui_tokens.CORAL_HOVER if lit else ui_tokens.CORAL) if fill is ui_tokens.CORAL
               else (ui_tokens.HIGHLIGHT if lit else fill or ui_tokens.RAISED), 7)
    size = 12
    text = view.elide(label, rect[2] - 12, size)
    view.text(text, rect[0] + (rect[2] - view.measure(text, size)) / 2, rect[1] + rect[3] / 2 - 4, size,
              ink or ui_tokens.TEXT)
    _hit(view, state, rect, action, value, width, height, clip)


def _focused(popup, action, value):
    rows, cursor = popup.get("rows") or [], popup.get("cursor")
    if not popup.get("keyboard") or cursor is None or cursor >= len(rows):
        return False
    row = rows[cursor]
    return (action, value) == ("confirm", row["id"]) if row["kind"] == "confirm" else False


def _banner_rows(view, banner, width):
    if banner is None:
        return ()
    from .display_text import shown
    kind, text, _ = banner
    room = layout.panel_width(width) - 12 - 24 - (70 if kind == "undo" else 0)
    return view.wrap(shown(text), max(1, room), 12, view._font)


def _banner(view, state, popup, rect, rows, width, height):
    bx, by, bw, bh = rect
    kind, _, value = popup["banner"]
    view.shape(bx, by, bw, bh, ui_tokens.CORAL_SOFT if kind == "error" else ui_tokens.TEAL_SOFT, 8)
    top = by + (bh + (len(rows) - 1) * BANNER_LINE_HEIGHT) / 2 - 4
    for index, (line, _) in enumerate(rows):
        view.text(line.rstrip(), bx + 10, top - index * BANNER_LINE_HEIGHT, 12, ui_tokens.TEXT, shaped=False)
    if kind == "undo":
        _button(view, state, popup, (bx + bw - 66, by + (bh - 24) / 2, 60, 24), "undo", value,
                iface_(UNDO), width, height, ink=ui_tokens.TEAL)


def _header(view, state, popup, rect, width, height):
    """The Recently Deleted page's Back button, its name and how long its chats stay."""
    hx, hy, hw, hh = rect
    back = (hx + 2, hy + hh / 2 - 13, 26, 26)
    cx, cy = back[0] + 13, back[1] + 13
    if _lit(popup, "back", None):
        view.shape(*back, ui_tokens.HIGHLIGHT, 7)
    view.stroke(cx + 2, cy + 5, cx - 3, cy, ui_tokens.TEXT, 1.6)
    view.stroke(cx - 3, cy, cx + 2, cy - 5, ui_tokens.TEXT, 1.6)
    _hit(view, state, back, "back", None, width, height)
    view.text(view.elide(iface_(DELETED_PAGE), hw - 44, 13), hx + 36, hy + hh - 19, 13)
    days = _keep_days()
    view.text(view.elide(plural_(days, "Chats here are removed after {count} day.",
                                 "Chats here are removed after {count} days."), hw - 44, 11),
              hx + 36, hy + 6, 11, ui_tokens.MUTED)


def _keep_days():
    from .conversations import KEEP_DAYS
    return KEEP_DAYS


def _row(view, state, popup, controller, index, row, rect, clip, width, height):
    rx, ry, rw, rh = rect
    kind = row["kind"]
    if kind in ("note", "heading"):   # A heading groups the list by day (conversations_layout.GROUPS).
        size = 11 if kind == "heading" else 12
        view.text(view.elide(iface_(row["label"]), rw - 20, size), rx + 10, ry + rh / 2 - 4, size, ui_tokens.MUTED)
        return
    keyboard = popup.get("keyboard") and popup.get("cursor") == index
    action = layout.ACTIONS.get(kind, "").replace(PREFIX, "")
    pointed = keyboard or (action and _lit(popup, action, row["id"])) or any(
        _lit(popup, name, row["id"]) for name in ("rename", "delete"))
    if pointed and kind not in {"rename", "confirm"}:
        view.shape(rx, ry + 1, rw, rh - 2, ui_tokens.HIGHLIGHT, 9)
    if keyboard:
        from . import ui_kit
        ui_kit.focus_ring(view, (rx, ry + 1, rw, rh - 2), 9, 1.0)
    if kind == "new":
        view.icon("plus", rx + 17, ry + rh / 2, ui_tokens.TEAL)
        view.text(iface_(NEW), rx + 34, ry + rh / 2 - 4.5, 13)
        _hit(view, state, rect, action, None, width, height, clip)
    elif kind == "scope":
        # Two chips across the row: this file's chats, or every chat (search ignores it and covers all).
        gap, pad = 6, 9
        chip = (rw - 2 * pad - gap) / 2
        for index, (value, label) in enumerate((("file", layout.THIS_FILE), ("all", layout.ALL_CHATS))):
            left = rx + pad + index * (chip + gap)
            chip_rect = (left, ry + (rh - 26) / 2, chip, 26)
            chosen = row.get("scope", "all") == value
            lit = chosen or _lit(popup, "scope", value)
            view.shape(*chip_rect, ui_tokens.TEAL_TINT if chosen else
                       (ui_tokens.HIGHLIGHT if lit else ui_tokens.PANEL), 8)
            size = 12
            text = iface_(label)
            view.text(view.elide(text, chip - 16, size),
                      left + (chip - view.measure(view.elide(text, chip - 16, size), size)) / 2,
                      ry + rh / 2 - 4, size, ui_tokens.TEAL if chosen else ui_tokens.MUTED)
            _hit(view, state, chip_rect, "scope", value, width, height, clip)
    elif kind == "rename":
        field = (rx + 6, ry + rh - 6 - 30, rw - 12, 30)
        _field(view, field, popup["rename"][1], layout.shown_title(row["record"]), True)
        view.text(view.elide(iface_(RENAME_HINT), rw - 24, 11), rx + 12, ry + 7, 11, ui_tokens.MUTED)
    elif kind == "confirm":
        view.shape(rx, ry + 1, rw, rh - 2, ui_tokens.CORAL_SOFT, 9)
        title = layout.shown_title(row["record"])
        view.text(view.elide(iface_(QUESTION, title=title), rw - 24, 13), rx + 12, ry + rh - 22, 13)
        from .conversations_ui import keep_sentence
        cancel, delete = layout.confirm_buttons(rect)
        try:
            keep = keep_sentence()
        except (TypeError, ValueError, KeyError):   # A catalogue gap is no reason to lose the row's buttons.
            keep = ""
        if keep:
            view.text(view.elide(keep, rw - 24, 11), rx + 12, ry + rh - 40, 11, ui_tokens.SUBTITLE)   # On coral.
        _button(view, state, popup, cancel, "cancel", row["id"], iface_(CANCEL), width, height, clip)
        _button(view, state, popup, delete, "confirm", row["id"], iface_(DELETE), width, height, clip,
                fill=ui_tokens.CORAL, ink=ui_tokens.INK)
    elif kind == "deleted":
        from .ui_formats import format_when
        restore = (rx + rw - 8 - 76, ry + (rh - 26) / 2, 76, 26)
        view.text(view.elide(layout.shown_title(row["record"]), rw - 110, 13), rx + 12, ry + rh - 20, 13)
        view.text(view.elide(iface_(DELETED_ON, date=format_when(row["deleted"])), rw - 110, 11.5), rx + 12, ry + 9,
                  11.5, ui_tokens.MUTED)
        _button(view, state, popup, restore, "restore", row["id"], iface_(RESTORE), width, height, clip)
    else:
        _chat(view, state, popup, controller, row, rect, pointed, clip, width, height)


def _chat(view, state, popup, controller, row, rect, pointed, clip, width, height):
    from . import ui
    from .ui_formats import format_when   # The row says its day, not only a clock time (2026-12-09).
    rx, ry, rw, rh = rect
    record, identity = row["record"], row["id"]
    if identity == controller.state["id"]:   # The chat on screen: a teal mark at the row's start.
        view.shape(rx + 3, ry + 12, 3, rh - 24, ui_tokens.TEAL, 1.5)
    room = rw - 26 - (64 if pointed else 0)
    view.text(view.elide(layout.shown_title(record), room, 13), rx + 14, ry + rh - 20, 13)
    other = ui._controllers.get(identity)
    status, color = None, ui_tokens.MUTED
    if other is not None and any(getattr(call, "approval", False) for call in other.pending.values()):
        status, color = iface_(WAITING), ui_tokens.AMBER
    elif other is not None and other.busy:
        status, color = iface_(WORKING), ui_tokens.TEAL
    # Always with its day: the group heading may be scrolled out of view, and a bare clock time then reads as
    # "today" for a chat from yesterday (2026-12-09).
    used = format_when(record["updated"]) if record.get("updated") else ""
    line = join([part for part in (status, used, row.get("snippet")) if part])
    view.text(view.elide(line, room, 11.5), rx + 14, ry + 9, 11.5, color if status and not row.get("snippet")
              else ui_tokens.MUTED)
    # While the row's buttons show, Open covers only what is left of it: a press inside two consent regions is
    # refused as ambiguous, which made Rename and Delete do nothing (2026-12-08).
    _hit(view, state, (rx, ry, rw - 64, rh) if pointed else rect, "open", identity, width, height, clip)
    if pointed:
        rename, delete = layout.buttons(rect)
        for button, name in ((rename, "rename"), (delete, "delete")):
            if _lit(popup, name, identity):
                view.shape(*button, ui_tokens.HIGHLIGHT if name == "rename" else ui_tokens.CORAL_SOFT, 7)
            ink = ui_tokens.CORAL if name == "delete" and _lit(popup, name, identity) else ui_tokens.TEXT
            cx, cy = button[0] + button[2] / 2, button[1] + button[3] / 2
            if name == "rename":
                view.icon("pencil", cx - 1, cy, ink)
            else:
                _trash(view, cx, cy, ink)
            _hit(view, state, button, name, identity, width, height, clip)


def _trash(view, x, y, color):
    """A bin: its lid with a handle, and its body with two ribs. Strokes only; a symbol, never mirrored."""
    view.stroke(x - 6, y + 5, x + 6, y + 5, color, 1.3)
    view.stroke(x - 2, y + 7, x + 2, y + 7, color, 1.3)
    for a, b in (((-4.5, 5), (-3.5, -6)), ((-3.5, -6), (3.5, -6)), ((3.5, -6), (4.5, 5)),
                 ((-1.3, 2.5), (-1.1, -3.5)), ((1.3, 2.5), (1.1, -3.5))):
        view.stroke(x + a[0], y + a[1], x + b[0], y + b[1], color, 1.2)


# Keys and clicks -----------------------------------------------------------------------------------------------------

def key(context, controller, state, event):
    """A key press in the open popover (``chat_view.popover_event``): Esc steps back while ``esc_back``."""
    popup = state.get("popover") or {}
    if not popup.get("conversations"):
        return
    rows = popup.get("rows") or []
    cursor = popup.get("cursor")
    text = "" if event.ctrl or event.oskey else getattr(event, "unicode", "") or ""
    paste = composer_keys.clipboard_action(event) == "paste"
    field_kind = 'V' if paste else event.type
    command = paste or (field_kind != 'V' and composer_keys.primary_only(event))
    clipboard = lambda: context.window_manager.clipboard
    if popup.get("rename"):
        identity, fs = popup["rename"]
        outcome = field_key(fs, field_kind, text, command, clipboard)
        if outcome == "submit":
            dispatch(context, controller, state, PREFIX + "save", identity)
        elif outcome == "cancel":
            popup["rename"] = None
        return
    if popup.get("confirm"):
        if event.type in {'RET', 'NUMPAD_ENTER'}:
            dispatch(context, controller, state, PREFIX + "confirm", popup["confirm"])
        elif event.type == 'ESC':
            popup["confirm"] = None
        return
    if event.type == 'ESC':
        if popup["search"].text:
            popup["search"] = FieldState(editing=True)
            popup.update(scroll=0, cursor=None, keyboard=False)
        elif popup["page"] == "deleted":
            dispatch(context, controller, state, PREFIX + "back", None)
        return
    stops = layout.stops(rows)
    if event.type in {'UP_ARROW', 'DOWN_ARROW', 'HOME', 'END'} and stops:
        if event.type == 'HOME' or (cursor not in stops and event.type == 'DOWN_ARROW'):
            cursor = stops[0]
        elif event.type == 'END' or cursor not in stops:
            cursor = stops[-1]
        else:
            cursor = stops[max(0, min(len(stops) - 1, stops.index(cursor) + (-1 if event.type == 'UP_ARROW' else 1)))]
        popup.update(cursor=cursor, keyboard=True, hover=None)
        if popup.get("layout") and cursor < len(popup["layout"]["rows"]):
            popup["scroll"] = layout.reveal(popup["layout"], cursor)
        return
    row = rows[cursor] if cursor is not None and cursor < len(rows) else None
    if event.type in {'RET', 'NUMPAD_ENTER'}:
        if row is not None and row["kind"] == "scope":   # Return switches the scope the row offers.
            dispatch(context, controller, state, PREFIX + "scope", "all" if row.get("scope") == "file" else "file")
        elif row is not None and row["kind"] in layout.ACTIONS:
            dispatch(context, controller, state, layout.ACTIONS[row["kind"]], row["id"])
        return
    if event.type == 'F2' and row is not None and row["kind"] == "chat":
        dispatch(context, controller, state, PREFIX + "rename", row["id"])
        return
    if event.type == 'DEL' and not popup["search"].text and row is not None and row["kind"] == "chat":
        dispatch(context, controller, state, PREFIX + "delete", row["id"])
        return
    if popup["page"] == "deleted":
        return
    before = popup["search"].text
    field_key(popup["search"], field_kind, text, command, clipboard)
    popup["search"].editing = True   # Return and Esc never end the search field: they act on the list.
    if popup["search"].text != before:
        popup.update(scroll=0, keyboard=bool(popup["search"].text.strip()), banner=None)


def dispatch(context, controller, state, action, value):
    """A click on (or Return over) one of the popover's controls; ``action`` starts with ``PREFIX``."""
    import bpy
    from . import conversations, conversations_ui as actions, ui
    from .display_text import Text
    popup = state.get("popover")
    if not popup:
        return
    name = action[len(PREFIX):]
    if name == "search":
        popup.update(rename=None, confirm=None)
    elif name == "new":
        state.pop("popover", None)
        bpy.ops.angelo.new_chat()
    elif name == "open":
        state.pop("popover", None)
        if value != controller.state["id"]:
            bpy.ops.angelo.switch_session(session_id=value)
    elif name == "rename":
        record = ui._sessions.records.get(value) or {}
        from .sessions import UNTITLED
        text = record.get("title", "") if record.get("title") != UNTITLED else ""
        popup.update(rename=(value, FieldState(text=text, editing=True)), confirm=None, banner=None)
        _focus(popup, value)
    elif name == "save":
        title, reason = actions.rename(value, popup["rename"][1].text)
        popup["rename"] = None
        popup["banner"] = ("error", reason, None) if reason else None
    elif name == "delete":
        popup.update(confirm=value, rename=None, banner=None)
        _focus(popup, value)
    elif name == "cancel":
        popup.update(confirm=None, rename=None)
    elif name == "confirm":
        title = actions.title_of(value)
        entry, reason = actions.delete(value)
        popup["confirm"] = None
        if reason:
            popup["banner"] = ("error", reason, None)
        else:
            message = Text(actions.delete_template(entry, DELETED), title=title)
            popup["banner"] = ("undo", message, value)
        _follow(popup, ui)
    elif name in {"undo", "restore"}:
        record, reason = actions.restore(value)
        popup["banner"] = ("error", reason, None) if reason else None
        _follow(popup, ui)
    elif name == "scope":
        popup.update(scope=value if value in ("file", "all") else "all", scroll=0, cursor=None, keyboard=False)
    elif name == "deleted_page":
        popup.update(page="deleted", scroll=0, cursor=None, keyboard=False, rename=None, confirm=None)
    elif name == "back":
        popup.update(page="list", scroll=0, cursor=None, keyboard=False)
    popup["deleted"] = conversations.entries(ui.state_directory())
    if popup.get("page") == "deleted" and not popup["deleted"] and name != "deleted_page":
        popup["page"] = "list"


def _focus(popup, identity):
    rows = popup.get("rows") or []
    popup["cursor"] = next((i for i, row in enumerate(rows) if row["id"] == identity), popup.get("cursor"))


def _follow(popup, ui):
    """The popover stays open on the chat now shown (a delete of the shown chat switched to another)."""
    current = ui.get_controller()
    popup.update(session=current.state["id"], connection=current.selection_connection_id, cursor=None, keyboard=False)


_ticking = [False]


def _keep_drawing():
    """Redraw the open popover until the search index has read every chat (``conversation_search``)."""
    import bpy
    if _ticking[0]:
        return
    _ticking[0] = True
    bpy.app.timers.register(_tick, first_interval=0.02)


def _tick():
    import bpy
    from . import chat_view, conversations_delete as rules, console, live_windows, ui
    open_areas = []
    for window in live_windows.windows(bpy.context.window_manager):
        for area in live_windows.areas(window):
            popup = chat_view._views.get(area.session_uid, {}).get("popover")
            if console.is_chat(area) and popup and popup.get("conversations"):
                open_areas.append(area)
    if not open_areas or ui._sessions is None or rules.search_index(ui).complete:
        _ticking[0] = False
        for area in open_areas:
            area.tag_redraw()
        return None
    for area in open_areas:
        area.tag_redraw()
    return 0.02
