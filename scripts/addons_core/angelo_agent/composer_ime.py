# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The composer and an input method (IME: Japanese, Korean, Chinese and the like).

API:
    handle(event, window, state, line, session=None, controller=None, accepts=True) -> bool
        From the chat's input handler (``chat_view``), before the composer's keys. True when the event was the input
        method's: a composition event (committed text goes through ``composer_input.insert``), or a key the input
        method is using while it composes (Backspace, arrows, Return edit the composition, never the draft).
    preview(state, line, session) -> Preview | None    the draft as drawn while composing (``chat_view`` lays it out)
    caret(state, line) -> int                 the caret the composer draws: inside the composition while composing
    draw_marks(view, state, size, line_height)  the composition's underlines, over the draft's rows
    place(state, x, y, height, accepts, line)       the candidate window at the caret (``Window.ime_attach``), or released
    release(window_pointer)                   the chat let go of the keyboard: the input method goes with it

Blender 5.3 made the Console an input method client (``console_main_region_cursor_ime``, ``console.insert``). The
chat composer is drawn over a Console area by Python, so the stock path placed the candidate window at the Console's
own hidden line, drew no composition and inserted the commit past the composer: no selection replaced, no Undo, no
redraw until the next event (2.0.0 check, then numbered 1.1.0; the B2 report of 2026-11-11). Here the composer owns
the session itself (``wmIMEOwnerType::Script``, ``WM_window_IME_script_attach``): it keeps the keyboard wherever the
pointer is, as the composer does for typing.

A composition replaces the selection when it is committed, so the preview shows it in the selection's place. Offsets
from the window (``ime_composition_cursor``, ``ime_composition_selection``) are characters; -1 is "not reported".
"""

import sys
from collections import namedtuple

from . import composer_input
from .chat_composer import column_x, cursor_position

EVENTS = frozenset({"IME_COMPOSITE_START", "IME_COMPOSITE_EVENT", "IME_COMPOSITE_END"})
# Not keys: the pointer, the wheel and the trackpad still act while composing (an input method ignores them).
_POINTER_PREFIXES = ("MOUSE", "WHEEL", "TRACKPAD", "NDOF", "TIMER", "EVT_", "WINDOW_")
_ATTACHED = {}   # Window session number -> the field that attached its input method.
Field = namedtuple("Field", "area session line")

# ``value``: the draft as drawn; ``caret``: inside the composition; ``span``: the composition (start, end);
# ``segment``: the part being converted (start, end) or None. All in characters of ``value``.
Preview = namedtuple("Preview", "value caret span segment")


def _keyboard(event):
    kind = event.type or ""
    if kind in EVENTS or kind.endswith("MOUSE") or kind.startswith(_POINTER_PREFIXES) or kind == "NONE":
        return False
    return event.value in {"PRESS", "RELEASE"}


def composing(window):
    return bool(getattr(window, "is_ime_composing", False))


# A TSF composition may stay outside Blender's IMM preedit events. Only ask
# on keys that would edit/accept that composition, never on draws or mouse moves.
_TSF_KEYS = frozenset({"BACK_SPACE", "DEL", "RET", "NUMPAD_ENTER", "LEFT_ARROW", "RIGHT_ARROW",
                       "UP_ARROW", "DOWN_ARROW", "HOME", "END", "ESC", "SPACE"})


def _windows_owns_key(event, window, state, accepts):
    if (sys.platform != "win32" or event.type not in _TSF_KEYS or not accepts
            or not state.get("focused", True) or getattr(window, "ime_owner", None) != "SCRIPT"):
        return False
    from . import composer_ime_windows
    return composer_ime_windows.composing()


def _selection_utf16(draft):
    start, end = draft.selection or (draft.caret, draft.caret)
    if draft.value.isascii():
        return start, end
    first = len(draft.value[:start].encode("utf-16-le")) // 2
    return first, first + len(draft.value[start:end].encode("utf-16-le")) // 2


def _replacement(value, bounds):
    """AppKit document offsets to character indices. Never guess at a stale or split surrogate range."""
    start, end = bounds
    data = value.encode("utf-16-le")
    if not 0 <= start <= end <= len(data) // 2:
        return None
    try:
        return len(data[:2 * start].decode("utf-16-le")), len(data[:2 * end].decode("utf-16-le"))
    except UnicodeDecodeError:
        return None


def _track(state, window, kind, replacement):
    """What the composer shows of the composition after this event (``state["composer_ime"]``)."""
    text = "" if kind == "IME_COMPOSITE_END" or not composing(window) else (window.ime_composition or "")
    if not text:
        state.pop("composer_ime", None)
        return
    cursor = window.ime_composition_cursor
    segment = tuple(window.ime_composition_selection)
    state["composer_ime"] = (text, cursor, segment, replacement)


def _changed(field, session, line):
    return field.session != session or not composer_input._same_line(field.line, line)


def handle(event, window, state, line, session=None, controller=None, accepts=True):
    if event.type in EVENTS:
        field = _ATTACHED.get(window.session_uid)
        if field and _changed(field, session, line):
            # A chat switch can precede both the next draw and the queued result.
            _ATTACHED.pop(window.session_uid)
            window.ime_detach()
            state.pop("composer_ime", None)
            return True
        if not accepts or line is None:
            state.pop("composer_ime", None)
            return True
        replacement = None
        if event.type == "IME_COMPOSITE_EVENT":
            bounds = tuple(getattr(window, "ime_replacement", (-1, -1)))
            if bounds != (-1, -1):
                replacement = _replacement(line.body, bounds)
                if replacement is None:
                    state.pop("composer_ime", None)
                    return True
            result = window.ime_result
            if result or (replacement is not None and not window.ime_composition):
                # Corrections (including deletions) undo separately from the original phrase.
                kind = "replace" if replacement is not None else "type"
                composer_input.insert(state, line, result, kind, session=session, controller=controller,
                                      replacement=replacement)
                state["composer_goal"] = None
        state["ime_target"] = True
        _track(state, window, event.type, replacement)
        return True   # Never the Console's: ``console.insert`` would type past the composer.
    return _keyboard(event) and (composing(window) or _windows_owns_key(event, window, state, accepts))


def preview(state, line, session=None):
    ime = state.get("composer_ime")
    if ime:
        import bpy
        # Focus can end without a final event reaching this field (popup or detach).
        window = bpy.context.window
        field = _ATTACHED.get(window.session_uid) if window else None
        if (line is None or not composing(window)
                or (field and _changed(field, session if session is not None else state.get("composer_session"), line))):
            state.pop("composer_ime", None)
            ime = None
    if not ime:
        state.pop("composer_ime_shown", None)
        return None
    text, cursor, segment, replacement = ime
    draft = composer_input._draft(state, line)
    start, end = replacement or draft.selection or (draft.caret, draft.caret)
    value = draft.value[:start] + text + draft.value[end:]
    inside = cursor if 0 <= cursor <= len(text) else len(text)
    shown_segment = None
    if 0 <= segment[0] < segment[1] <= len(text):
        shown_segment = (start + segment[0], start + segment[1])
    shown = Preview(value, start + inside, (start, start + len(text)), shown_segment)
    state["composer_ime_shown"] = shown   # The draw's caret and underlines (``caret``, ``draw_marks``).
    return shown


def caret(state, line):
    shown = state.get("composer_ime_shown")
    return shown.caret if shown else cursor_position(line)


def draw_marks(view, state, size, line_height):
    """A thin underline under the composition and a thick one under the part being converted, as text fields do."""
    shown = state.get("composer_ime_shown")
    if not shown:
        return
    from . import ui_tokens
    for value, offset, y in state.get("draft_rows", ()):
        for span, thickness in ((shown.span, 1), (shown.segment, 2)):
            if span is None or span[1] <= span[0]:
                continue   # No segment reported (macOS and Wayland report none), or an empty composition.
            begin, end = span
            left, right = max(begin, offset), min(end, offset + len(value))
            if right <= left:
                continue
            x = column_x(value, left - offset, size)
            view.shape(x, y - 4, column_x(value, right - offset, size) - x, thickness, ui_tokens.TEXT)


def place(state, x, y, height, accepts, line=None):
    """Called by the composer's draw with its caret (layout units, the caret's bottom). The composer that has the
    keyboard, or that a composition went to, holds the window's input method at its caret; the others leave it."""
    import bpy
    context = bpy.context
    window, region, area = (getattr(context, name, None) for name in ("window", "region", "area"))
    if window is None or region is None or area is None or not hasattr(window, "ime_attach"):
        return   # Drawn outside a window (a GUI check's off-screen draw), or a Blender without the session API.
    pointer, here = window.session_uid, area.session_uid
    if not composing(window):
        state.pop("ime_target", None)
    field = _ATTACHED.get(pointer)
    if accepts and (state.get("focused", True) or state.get("ime_target")):
        session = state.get("composer_session")
        if field and (field.area != here or _changed(field, session, line)):
            window.ime_detach()
        selection = {}
        if sys.platform == "darwin" and line is not None and hasattr(window, "ime_replacement"):
            start, end = _selection_utf16(composer_input._draft(state, line))
            selection = dict(selection_start=start, selection_end=end)
        scale = state.get("text_scale") or 1.0   # The draw's one scale: layout units to region pixels.
        attached = window.ime_attach(int(region.x + x * scale), int(region.y + y * scale),
                                     max(1, int(height * scale)), **selection)
        if attached:
            _ATTACHED[pointer] = Field(here, session, line)
        else:
            _ATTACHED.pop(pointer, None)
    elif field and field.area == here:
        _ATTACHED.pop(pointer, None)
        window.ime_detach()


def release(window_pointer):
    """The chat let go of the keyboard in the window ``window_pointer``: the session its composer held ends."""
    if _ATTACHED.pop(window_pointer, None) is None:
        return
    import bpy
    from . import live_windows
    # A window between screens is still found: ending the session never touches its screen.
    window = live_windows.find(getattr(bpy.context, "window_manager", None), live_windows.session(window_pointer), live=False)
    if window is not None:
        window.ime_detach()


def clear():
    """The add-on unregisters: no session it began outlives it."""
    for window_pointer in list(_ATTACHED):
        release(window_pointer)
