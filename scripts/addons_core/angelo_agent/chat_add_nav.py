# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the composer's + menu (the launcher) shows and how a person moves through it. Blender only in ``dispatch``.

The popover dict (``chat_view``'s ``state["popover"]``, kind ``"add"``) holds the view: the top level (the grid),
a group's page (``page``: a group opened in place of the grid, never inline) or search results (``query``, typed with
the menu open). The menu always opens at the top level and remembers nothing between openings (1.0.8: open groups
remembered across launches pushed features below the fold). ``esc_back`` tells ``chat_view`` that Esc belongs to the
menu (it clears the search or goes back) instead of closing it.

Keyboard: typing searches; the arrow keys move over the stops the last draw recorded (``stops``: action, value, row,
column), Up and Down by row to the nearest column, Left and Right along a row, Left from a page's first column goes
back; Tab and Shift+Tab walk every stop; Home and End jump; Return activates; Backspace edits the search or, with
none, goes back.
"""

from . import chat_add_layout, chat_destinations, composer_keys
from .ui_shell.projections import project_feature_keywords
from .ui_text import iface_, n_

SEARCH = n_("Search Angelo")
SEARCH_SHORT = n_("Search", "Angelo")   # The placeholder when the whole one has no room (a narrow chat, a large
# scale). Angelo's context: Blender's own "Search" won in German ("Suchbereich", a search area) and Arabic (too long to
# fit, so the field showed no placeholder at all at 1.25x).
HINT = n_("Point at anything to see what it does. Type to search.")
NO_MATCH = n_("Nothing matches “{query}”")
UNAVAILABLE_MODE = n_("Switch to Object Mode or check your selection first")
UNAVAILABLE_CONTEXT = n_("Not available for the current selection or scene")
QUERY_LIMIT = 80
# English search aliases for v2.5.0 tools so workflow terms not in a feature's title still match immediately.
_FEATURE_KEYWORDS = {
    "animator_pack": "puppet tactile tween breakdown ghost motion trail space switcher picker",  # i18n: search aliases
    "garment_studio": "wrinkle fold drape pattern sew zipper retopo pocket fabric cloth",  # i18n: search aliases
    "char_conform": "conform silhouette head body wrap turnaround template shape key anatomy",  # i18n: search aliases
    "rig_transfer": "transfer rig skinning weights bind armature skeleton cor helper corrective shape key joints refit studio donor fingers",  # i18n: search aliases
    "char_precision": "retopo set flow smart extrude rbf corrective 5-view",  # i18n: search aliases
    "light_mixer": "gobo ies light mixer exposure solo mute",  # i18n: search aliases
    "volume_array": "sdf csg array metric uv snap phyllotaxis",  # i18n: search aliases
    "shelves_migrator": "pie shelf shelves migrator guide coach",  # i18n: search aliases
    "takes": "takes override clay batch render",  # i18n: search aliases
    "cloth_refit": "refit multilayer garment armor clipping",  # i18n: search aliases
}
_REGISTRY_KEYWORDS = project_feature_keywords()


def mode(popup):
    return "search" if popup.get("query") else "page" if popup.get("page") else "top"


def _reset(popup):
    popup.pop("notice", None)
    popup.update(scroll=0, cursor=None, cursor_key=None, hover=None, pending=None, keyboard=False)
    popup["esc_back"] = bool(popup.get("query") or popup.get("page"))


def open_page(popup, group_id):
    """Open ``group_id``'s page. Opened from a collapsed section's page (or More), Back returns there; from anywhere
    else Back goes to the top level (one group's page replacing another's leaves no trail)."""
    current = popup.get("page") or ""
    holder = current.startswith(chat_destinations.SECTION_PAGE) or current == chat_destinations.MORE_PAGE
    if holder and current != group_id and not popup.get("query"):
        popup.setdefault("page_back", []).append(current)
    else:
        popup["page_back"] = []
    popup.update(page=group_id, query="")
    _reset(popup)
    popup["reveal_selected"] = True   # A page opens with its chosen row (a picked base mesh) in view.


def back(popup):
    """Back one page: to the page this one was opened from, else the top level."""
    trail = popup.get("page_back") or []
    popup["page"] = trail.pop() if trail else None
    _reset(popup)


def set_query(popup, value):
    popup["query"] = value[:QUERY_LIMIT]
    _reset(popup)


def _folded(text):
    return " ".join(text.replace("​", "").casefold().split())


def search(query, chosen, fit_target, worker, shown, *, overflow=()):
    """Every feature and every row inside a group whose title (or whose group's title) holds ``query``, in menu order,
    as rows for the list (a group's own row opens its page). ``shown(row, key)`` is the text as drawn. A row inside a
    group carries its group's title as its subtitle, so the person sees where it lives."""
    wanted = _folded(query)
    if not wanted:
        return []
    groups = [entry["value"] for entry in chat_destinations.entries(worker) if entry["kind"] == "group"]
    found, group = [], None
    for row in [*overflow, *chat_destinations.menu_rows(chosen, fit_target, set(groups), worker)]:
        if row["kind"] == "group":
            group = row
        elif not row.get("depth"):
            group = None
        if row["kind"] not in ("row", "group"):
            continue
        # As shown, and as written in the source: match title, subtitle, and any optional keywords.
        title = _folded(shown(row, "label")) + "\n" + _folded(_source(row))
        sub = _folded(shown(row, "subtitle")) + "\n" + _folded(_source_subtitle(row))
        kw = _folded(" ".join(str(k) for k in (row.get("keywords") or ())))
        fid = row.get("feature") or ""
        extra = _folded(_FEATURE_KEYWORDS.get(fid, ""))
        reg_kw = _folded(_REGISTRY_KEYWORDS.get(fid, ""))
        haystack = "\n".join(part for part in (title, sub, kw, extra, reg_kw) if part)
        place = (_folded(shown(group, "label")) + "\n" + _folded(_source(group))) \
            if group is not None and row is not group else ""
        if wanted in haystack or (place and wanted in place):
            result = dict(row, depth=0, open=False)   # A group's result opens its page: a closed chevron.
            if row.get("depth") and group is not None:   # Where it lives, then what it does (the row's own lines).
                own, place = shown(row, "subtitle"), shown(group, "label")
                result.update(subtitle=chat_add_layout.joined(place, own) if own else place, shown_subtitle=True)
            found.append(result)
    return found


def _source(row):
    """A row's label as written in the source (an ``n_`` constant or a name), or ''."""
    label = row.get("label")
    return label if isinstance(label, str) else (label[0] if isinstance(label, tuple) and label else "")


def _source_subtitle(row):
    """A row's subtitle as written in the source (an ``n_`` constant or a name), or ''."""
    subtitle = row.get("subtitle")
    return subtitle if isinstance(subtitle, str) else (subtitle[0] if isinstance(subtitle, tuple) and subtitle else "")


def _move(stops, cursor, key, shift=False):
    """The stop the arrow, Tab, Home or End key moves to from ``cursor`` (an index into ``stops``: action, value, row,
    column). Left and Right step to the next column of the same row; Up and Down to the nearest column of the next
    row. ``key`` is already in reading direction (``key`` swaps Left and Right in a right-to-left language)."""
    if not stops:
        return None
    if cursor is None or cursor >= len(stops):
        return len(stops) - 1 if key in ("END", "UP_ARROW") or (key == "TAB" and shift) else 0
    if key == "HOME":
        return 0
    if key == "END":
        return len(stops) - 1
    if key == "TAB":
        return (cursor + (-1 if shift else 1)) % len(stops)
    _, _, row, column = stops[cursor][:4]
    if key in ("LEFT_ARROW", "RIGHT_ARROW"):
        ahead = [i for i, stop in enumerate(stops) if stop[2] == row
                 and (stop[3] > column if key == "RIGHT_ARROW" else stop[3] < column)]
        return min(ahead, key=lambda i: abs(stops[i][3] - column)) if ahead else cursor
    rows = sorted({stop[2] for stop in stops})
    position = rows.index(row) + (-1 if key == "UP_ARROW" else 1)
    if not 0 <= position < len(rows):
        return cursor
    candidates = [i for i, stop in enumerate(stops) if stop[2] == rows[position]]
    return min(candidates, key=lambda i: (abs(stops[i][3] - column), stops[i][3]))


def reveal(popup):
    """Scroll the list so the keyboard's stop is whole in view, before the next draw: the stops' rects are where the
    last draw put them (at ``layout["drawn_scroll"]``), so a second key before a redraw still lands right."""
    stops, cursor, geometry = popup.get("stops") or [], popup.get("cursor"), popup.get("layout") or {}
    if cursor is None or cursor >= len(stops) or len(stops[cursor]) < 5 or "area" not in geometry:
        return
    _, ry, _, rh = stops[cursor][4]
    ry += popup.get("scroll", 0) - geometry.get("drawn_scroll", 0)
    ly, lh = geometry["area"][1], geometry["area"][3]
    if ry + rh > ly + lh + 0.5 or ry < ly - 0.5:
        shift = (ly - ry) if ry < ly else -(ry + rh - ly - lh)
        popup["scroll"] = max(0, min(geometry.get("max_scroll", 0), popup.get("scroll", 0) + shift))


def key(popup, event, clipboard="", rtl=False):
    """One key press while the menu is open. Returns ``{"action", "value"}`` to dispatch (Return on the keyboard's
    stop), else None; the caller redraws. ``rtl``: the interface reads right to left, so the grid is mirrored and
    Left and Right swap (Right goes back from a page)."""
    kind = event.type
    if rtl and kind in ('LEFT_ARROW', 'RIGHT_ARROW'):
        kind = 'RIGHT_ARROW' if kind == 'LEFT_ARROW' else 'LEFT_ARROW'
    modifier = composer_keys.primary_only(event)
    query = popup.get("query", "")
    if kind == 'ESC':
        if query:
            set_query(popup, "")
        elif popup.get("page"):
            back(popup)
        return None
    if composer_keys.clipboard_action(event) == "paste":
        if clipboard:
            set_query(popup, query + " ".join(clipboard.split()))
        return None
    if kind in ('BACK_SPACE', 'DEL'):
        if query:
            set_query(popup, "" if modifier or kind == 'DEL' else query[:-1])
        elif popup.get("page"):
            back(popup)
        return None
    text = getattr(event, "unicode", "") or ""
    if (text and text.isprintable() and not (getattr(event, "ctrl", False) or getattr(event, "oskey", False))
            and not (text == " " and not query)):
        set_query(popup, query + text)
        return None
    stops = popup.get("stops") or []
    cursor = popup.get("cursor") if popup.get("keyboard") else None   # A pointer move hands focus to the pointer.
    if kind in ('UP_ARROW', 'DOWN_ARROW', 'LEFT_ARROW', 'RIGHT_ARROW', 'HOME', 'END', 'TAB'):
        if (kind == 'LEFT_ARROW' and mode(popup) == "page"
                and (cursor is None or cursor >= len(stops) or stops[cursor][3] == 0)):
            back(popup)
            return None
        rows = [i for i, stop in enumerate(stops) if stop[2] >= 0 and stop[0] != "popup_add_back"]
        if cursor is None and mode(popup) != "top" and rows and kind in ('DOWN_ARROW', 'TAB'):
            moved = rows[0]   # A page's (or the results') first row, not the bar above it.
        else:
            moved = _move(stops, cursor, kind, getattr(event, "shift", False))
        popup.update(cursor=moved, keyboard=True, hover=None, cursor_key=_key(stops, moved))
        reveal(popup)
        return None
    if kind in ('RET', 'NUMPAD_ENTER') and not getattr(event, "is_repeat", False) and cursor is not None and cursor < len(stops):
        keep = popup.get("cursor_key")   # The row the cursor was put on, wherever rows that arrived moved it.
        cursor = next((i for i, stop in enumerate(stops) if tuple(stop[:2]) == keep), None) if keep else cursor
        return {"action": stops[cursor][0], "value": stops[cursor][1]} if cursor is not None else None
    return None


def _key(stops, index):
    """A cursor's row by what it is (action, value), never by its place (connect_settle)."""
    return tuple(stops[index][:2]) if index is not None and 0 <= index < len(stops) else None


def _poll_operator(op):
    """Poll ``op`` with the same ``INVOKE_DEFAULT`` execution context dispatch uses."""
    poll = getattr(op, "poll", None)
    if not callable(poll):
        return True
    try:
        return bool(poll('INVOKE_DEFAULT'))
    except TypeError:
        return bool(poll())


def _poll_reason_from_class(bpy_mod, group, name, context):
    """Read-only probe of a Python operator's ``poll(cls, context)`` to capture ``cls.poll_message_set(...)``."""
    types_mod = getattr(bpy_mod, "types", None)
    cls = getattr(types_mod, f"{group.upper()}_OT_{name}", None) if types_mod is not None else None
    poll_fn = getattr(cls, "poll", None)
    func = getattr(poll_fn, "__func__", None)
    if cls is None or not callable(func):
        return ""
    captured = []

    class _ProbeMeta(type):
        def __getattr__(cls_self, attr):
            return getattr(cls, attr)

    class _Probe(metaclass=_ProbeMeta):
        @classmethod
        def poll_message_set(cls_self, msg, *args):
            if msg:
                captured.append(str(msg(*args)) if callable(msg) else str(msg))

    try:
        func(_Probe, context)
    except Exception:
        return ""
    return captured[-1].strip() if captured else ""


def _unavailable_reason(bpy_mod, group, name, context):
    """Why a + menu row's operator refused ``poll('INVOKE_DEFAULT')``, in the interface language."""
    message = _poll_reason_from_class(bpy_mod, group, name, context)
    if message:
        return iface_(message)
    current = getattr(context, "mode", "OBJECT")
    return iface_(UNAVAILABLE_MODE if current and current != "OBJECT" else UNAVAILABLE_CONTEXT)


def dispatch(context, controller, state, action, value):
    """A click (or Return) on one of the menu's tiles, rows, buttons or links."""
    import bpy
    from . import chosen_tools
    popup = state.get("popover") or {}
    popup.pop("notice", None)
    if action == "popup_add_group":   # A group opens as a page in the same menu.
        open_page(popup, value)
    elif action == "popup_add_back":
        back(popup)
    elif action == "popup_add_search":
        pass   # Typing goes to the search field whatever is focused; a click only says where it is.
    elif action == "popup_add_attach":
        state.pop("popover", None)
        bpy.ops.angelo.attach_reference('INVOKE_DEFAULT')
    elif action == "popup_add_fit":
        popup["fit"] = not popup.get("fit")
        controller.chosen_tools = [dict(choice, fit_selected=popup["fit"]) if choice["tool"] == value else choice
                                   for choice in getattr(controller, "chosen_tools", []) or []]
    elif action == "popup_add_open":
        operator, properties = _operator(popup, value)
        if operator:
            group, name = operator.split(".", 1)
            # undo=True: called from Python, an operator pushes no undo step otherwise (WM_operator_call_py), so what a
            # row creates (New Flow, a template) would be lost to the next Undo. Operators without UNDO push nothing.
            from . import grant_guard   # The person's click on a row: a grant it runs takes it (grant_guard).
            ops = grant_guard.clicked() if group == "angelo" else getattr(bpy.ops, group)
            op = getattr(ops, name)
            if not _poll_operator(op):
                popup["notice"] = _unavailable_reason(bpy, group, name, context)
            else:
                state.pop("popover", None)
                getattr(ops, name)('INVOKE_DEFAULT', True, **dict(properties))
        else:
            state.pop("popover", None)
    elif action == "popup_add_goal":   # A goal chip in the composer (goal_controls.choose); one per document.
        from . import goal_controls
        state.pop("popover", None)
        try:
            goal_controls.choose(controller)
        except goal_controls.NoGoalHere:   # A worker's chat or a connected app's: the row is never offered there.
            pass
        except goal_controls.HeldElsewhere:
            from .goal_text import held_elsewhere_notice
            controller.emit("message", {"role": "system", **held_elsewhere_notice()})
    elif action == "popup_add_plan":   # Plan mode: the chat becomes Read only and plans (planning_controls.start).
        from . import planning_controls
        state.pop("popover", None)
        planning_controls.start(controller, person=True)   # The person's press: a goal held here ends, and says so.
    elif action == "popup_add_composer":   # A composer control a narrow chat folded in (chat_destinations.FOLDED):
        from . import chat_view   # what its toolbar control does; its popover opens above + (chat_composer).
        state.pop("popover", None)
        control, payload = value if isinstance(value, tuple) else (value, None)
        chat_view.dispatch_action(context, controller, control, payload)
        return
    elif action == "popup_add_choose":   # A tool with one option (Work on hands): one click chooses it.
        controller.chosen_tools = chosen_tools.choose(getattr(controller, "chosen_tools", []) or [], value,
                                                      chosen_tools.tool(value).options[0][0])
        state.pop("popover", None)
    elif action == "popup_add_pick":
        tool_id, option = value
        controller.chosen_tools = chosen_tools.choose(getattr(controller, "chosen_tools", []) or [], tool_id, option,
                                                      fit_selected=bool(popup.get("fit")))
        if tool_id == "base_mesh":
            from . import base_mesh_downloads, human_base_meshes
            row = human_base_meshes.find(option)
            if row is not None and human_base_meshes.is_optional(row):
                base_mesh_downloads.start(row)
        state.pop("popover", None)
    else:
        from . import grant_authority, grant_guard
        if action in grant_guard.SHIELDED:   # Shielded overflow control (Revise plan, Stop planning): runs only in
            from . import chat_view          # its own C consent scope; an unarmed press keeps the menu open for its hint.
            if grant_authority.granting():
                state.pop("popover", None)
            chat_view.dispatch_action(context, controller, action, value)
            return
    controller.version += 1
    if context.area:
        context.area.tag_redraw()


def _operator(popup, value):
    """The operator and properties of the shown row or tile ``value`` names (``popup["rows"]``, then the top level)."""
    for row in list(popup.get("rows") or ()) + list(popup.get("entries") or ()):
        if row.get("action") == "popup_add_open" and row.get("value") == value:
            return row.get("operator"), row.get("properties") or ()
    return "", ()
