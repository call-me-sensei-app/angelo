# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Conversations popover's rows and geometry (``conversations_popover`` draws them). No ``bpy`` or GPU.

The popover hangs from the top of the chat, under the header's title that opens it: the search field, the Undo
banner after a delete, then the list (New chat, the conversations, newest first, or the matches) or the Recently
Deleted page, and a footer link to that page while it holds any chat. Rectangles are the chat canvas's unscaled
region coordinates, y up; a right-to-left language mirrors them as it mirrors the whole canvas (``canvas_rtl``).

Rows (``rows``): ``new``, ``chat`` (``record``, ``snippet``), ``rename`` and ``confirm`` (a chat being renamed or
asked about), ``deleted`` (a Recently Deleted chat), ``note`` (an empty list's sentence), ``heading`` (the list
without a search is grouped by when each chat was last used, ``GROUPS``, in local days). The keyboard stops on every
row but a note or a heading (``stops``).
"""

import time

from . import conversation_scope
from .ui_formats import local_date
from .ui_text import iface_, n_

MARGIN = 8
WIDTH = 400
SEARCH = 30
BANNER = 34
HEADER = 44
FOOTER = 32
SCOPE = 34
HEIGHTS = {"scope": SCOPE, "new": 36, "continue": 36, "chat": 46, "rename": 58, "confirm": 76, "deleted": 46, "note": 34, "heading": 24}
GROUPS = ((0, n_("Today")), (1, n_("Yesterday")), (7, n_("Previous 7 days")), (30, n_("Previous 30 days")),
          (None, n_("Earlier")))   # (days before today, up to and including; heading)
ACTIONS = {"new": "popup_conversations_new", "continue": "popup_conversations_continue",
           "chat": "popup_conversations_open", "deleted": "popup_conversations_restore"}


def shown_title(record):
    """A chat's title as the popover draws it: its own name (Rename) or the automatic one its first request gives
    (``conversation_name``), as written, or "New chat" in the interface language."""
    from .sessions import UNTITLED
    return iface_(UNTITLED) if record.get("title") == UNTITLED else record.get("title") or ""


def group(updated, now):
    """The heading of a chat last used at ``updated`` (seconds), counted in local calendar days before ``now``."""
    today, last_used = local_date(now), local_date(updated)
    if today is None or last_used is None:
        return GROUPS[-1][1]
    days = (today - last_used).days
    return next(label for limit, label in GROUPS if limit is None or days <= limit)


def rows(records, matches, popup, deleted=(), now=None, open_doc=None):
    """The rows of the open page. ``records``: the chat list, newest first; ``matches``: ``[(record, snippet)]``
    for the current query (None without one); ``deleted``: Recently Deleted entries (``conversations.entries``).
    Without a query, a ``scope`` row filters between this file and all chats when ``popup`` sets ``"scope"``, and a
    ``heading`` row starts each group of days (``group``)."""
    now = time.time() if now is None else now
    if popup.get("page") == "deleted":
        found = [{"kind": "deleted", "id": item["record"]["id"], "record": item["record"], "deleted": item["deleted"]}
                 for item in deleted]
        return found or [{"kind": "note", "id": None, "label": n_("Nothing was deleted recently.")}]
    scope = popup.get("scope") if matches is None else None
    has_scope = scope in ("file", "all")
    head = ([{"kind": "scope", "id": None, "scope": scope}] if has_scope else []) + [{"kind": "new", "id": None}]
    if popup.get("can_inherit"):
        head.append({"kind": "continue", "id": None})
    output = [] if matches is not None else head
    scoped = conversation_scope.filter_records(records, scope, open_doc, state_dir=popup.get("state_dir")) if has_scope else records
    listed = matches if matches is not None else [(record, None) for record in scoped]
    renaming, confirming = (popup.get("rename") or (None,))[0], popup.get("confirm")
    heading = None
    for record, snippet in listed:
        if matches is None and (label := group(record.get("updated") or 0, now)) != heading:
            heading = label
            output.append({"kind": "heading", "id": None, "label": label})
        kind = "rename" if record["id"] == renaming else "confirm" if record["id"] == confirming else "chat"
        output.append({"kind": kind, "id": record["id"], "record": record, "snippet": snippet})
    if matches is not None and not listed:
        output.append({"kind": "note", "id": None, "label": n_("No chats match your search.")})
    elif has_scope and not listed:
        output.append({"kind": "note", "id": None,
                       "label": conversation_scope.NO_FILE_CHATS if scope == "file" else conversation_scope.NO_CHATS})
    return output


def stops(found):
    return [index for index, row in enumerate(found) if row["kind"] not in ("note", "heading")]


def panel_width(width):
    return max(1, min(WIDTH, width - 2 * MARGIN))


def place(found, width, height, *, banner_height=0, header=False, footer=False, scroll=0):
    """Where everything goes for a chat canvas of ``width`` x ``height``: ``rect`` (the popover), ``search``,
    ``banner``, ``header``, ``footer`` (or None), ``list_rect`` (the clipped list), ``rows`` (one rect per row, at
    the clamped ``scroll``), ``scroll`` and ``max_scroll``."""
    w = panel_width(width)
    content = sum(HEIGHTS[row["kind"]] for row in found)
    banner_space = banner_height + 6 if banner_height else 0
    chrome = 10 + SEARCH + 8 + banner_space + (HEADER if header else 0) + (FOOTER if footer else 0) + 8
    h = max(1, min(height - 2 * MARGIN, chrome + content))
    x, top = MARGIN, height - MARGIN
    y = top - h
    cursor = top - 10 - SEARCH
    geometry = {"rect": (x, y, w, h), "search": (x + 9, cursor, w - 18, SEARCH)}
    cursor -= 8
    if banner_height:
        geometry["banner"] = (x + 6, cursor - banner_height, w - 12, banner_height)
        cursor -= banner_space
    if header:
        geometry["header"] = (x + 5, cursor - HEADER, w - 10, HEADER)
        cursor -= HEADER
    bottom = y + 8 + (FOOTER if footer else 0)
    geometry["footer"] = (x + 5, y + 6, w - 10, FOOTER - 4) if footer else None
    visible = max(0, cursor - bottom)
    maximum = max(0, content - visible)
    scroll = max(0, min(scroll, maximum))
    placed, top_y = [], cursor + scroll
    for row in found:
        rh = HEIGHTS[row["kind"]]
        placed.append((x + 5, top_y - rh, w - 10, rh))
        top_y -= rh
    geometry.update(list_rect=(x + 5, bottom, w - 10, visible), rows=placed, scroll=scroll, max_scroll=maximum)
    return geometry


def reveal(geometry, index):
    """The scroll that brings row ``index`` into view (the keyboard's cursor), else the current one."""
    _, ry, _, rh = geometry["rows"][index]
    _, ly, _, lh = geometry["list_rect"]
    scroll = geometry["scroll"]
    if ry < ly:
        scroll += ly - ry
    elif ry + rh > ly + lh:
        scroll -= ry + rh - ly - lh
    return max(0, min(scroll, geometry["max_scroll"]))


def buttons(rect):
    """A chat row's Rename and Delete buttons (26 px squares at its trailing end), in that order."""
    rx, ry, rw, rh = rect
    side, gap = 26, 4
    delete = (rx + rw - side - 8, ry + (rh - side) / 2, side, side)
    rename = (delete[0] - side - gap, delete[1], side, side)
    return rename, delete


def confirm_buttons(rect):
    """The Delete question's Cancel and Delete buttons, on its lower line at the trailing end."""
    rx, ry, rw, _ = rect
    delete = (rx + rw - 8 - 76, ry + 8, 76, 26)
    cancel = (delete[0] - 6 - 76, ry + 8, 76, 26)
    return cancel, delete
