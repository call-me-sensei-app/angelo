# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Window-local pointer capture and keyboard ownership for the chat canvas."""

from . import canvas_controls, chat_key_arming, chat_selection, composer_ime, composer_input, composer_keys
from .input_policy import bound, edits_field, follows_pointer, moves_focus, sent_away


def window_region(area):
    return next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None


def under_pointer(rect, event):
    return (rect is not None and rect.x <= event.mouse_x < rect.x + rect.width
            and rect.y <= event.mouse_y < rect.y + rect.height)


def pointer_event(event):
    return 'MOUSE' in event.type or event.type in {'TRACKPADPAN', 'TRACKPADZOOM', 'EVT_DROP'}


def drop_focus(areas, views):
    for area in areas:
        state = views.get(area.session_uid)
        if state is None:
            continue
        focused = state.get("focused")
        chat_key_arming.leave(state)
        state["focused"] = False
        if chat_selection.blur(state) or focused:
            area.tag_redraw()


def focus_composer(operator, areas, views, area):
    """Give ``area``'s composer keyboard focus and reset its caret blink to visible."""
    from . import chat_composer
    if operator.focused_area != area.session_uid:
        for other in areas:
            if other.session_uid != area.session_uid:
                other_state = views.get(other.session_uid)
                if other_state is not None and (other_state.get("focused") or other_state.get("transcript_focus")):
                    chat_key_arming.leave(other_state)
                    other_state["focused"] = False
                    chat_selection.blur(other_state)
                    other.tag_redraw()
    state = views.setdefault(area.session_uid, {})
    operator.focused_area = area.session_uid
    operator.just_sent = None
    state["focused"] = True
    chat_composer.touch_caret(state)
    return state


def startup_focus(areas, views, is_chat, fallback):
    chats = [(a.session_uid, views.get(a.session_uid, {})) for a in areas if is_chat(a)]
    focused = next((p for p, state in chats if state.get("focused")), None)
    if focused is None and not any("focused" in state or state.get("transcript_focus") for _, state in chats):
        return fallback.session_uid
    return focused


def cancel_click(operator, areas, views):
    pending = getattr(operator, "pending_click", None)
    if pending:
        pointer = pending[3]
        operator.pending_click = None
        for area in areas:
            if area.session_uid == pointer:
                state = views.get(pointer, {})
                chat_selection.invalidate_frame(state)
                canvas_controls.release(area.tag_redraw, state)
                return


def end_draft_drag(areas, views, commit=True, event=None):
    """Every chat drag in ``areas`` ends. A transcript bar's release pages only in the chat whose column it lands in
    (``event`` given: above or below the chat counts, a thumb pulled past the track's end; a neighbouring editor beside
    it does not, a stale end), never on a cancel or a release another surface took (``commit`` False)."""
    chats = {a.session_uid: views[a.session_uid] for a in areas if a.session_uid in views}
    if commit and event is not None:   # The chat still there (an area switched to another editor is none).
        from . import console
        commit = {a.session_uid for a in areas if a.x <= event.mouse_x < a.x + a.width and console.is_chat(a)}
    return composer_input.end_drag(chats, commit)


def _finish_transcript_drag(area, state):
    selection = state.get("transcript_selection")
    if selection is not None and selection.dragging:
        selection.dragging = False
        canvas_controls.release(area.tag_redraw, state)
        return True
    return False


def overlay_release(window):
    """Finish this window's chat gestures when an overlay takes the release."""
    from . import chat_view, live_windows
    areas, views = live_windows.areas(window), chat_view._views
    ended_bar = end_draft_drag(areas, views, commit=False)   # Another surface took the release: no page step.
    for area in areas:
        state = views.get(area.session_uid)
        if state is None:
            continue
        # The modal owns the pending click even if the overlay already cleared its pressed appearance.
        state["overlay_release_intercepted"] = True
        finished = _finish_transcript_drag(area, state)
        if state.get("pressed") is not None:
            chat_selection.invalidate_frame(state)
            canvas_controls.release(area.tag_redraw, state)
        elif ended_bar and not finished:
            area.tag_redraw()


def cancel_pointer(operator, areas, views, *, clear_completed=False):
    cancel_click(operator, areas, views)
    operator.dragging = False
    ended_bar = end_draft_drag(areas, views, commit=False)   # A cancel ends the bar's drag, never pages.
    for area in areas:
        state = views.get(area.session_uid, {})
        selection = state.get("transcript_selection")
        ended_range = selection and (selection.dragging or clear_completed) and chat_selection.clear(state)
        if ended_range or ended_bar:
            area.tag_redraw()


def note_event(event, window=None):
    """Every event the chat's window handler sees: the marble wait pauses while the person navigates or drags, and the
    window's keys are recorded (``canvas_focus.note_key``: a key's own press, which press armed a control)."""
    from . import canvas_focus, marble_host
    marble_host.note_event(event.type, event.value)
    canvas_focus.note_key(event, window=window)


def window_left(operator, areas, views):
    """The window lost the keyboard (the system's window switcher, another app): every pointer gesture ends, a refused
    press's too (as a pending click), and a key armed on a chat control is let go, so its release after coming back
    dispatches nothing (review of 620dc5965df: Return held on a focused Send fired on its release)."""
    from . import canvas_focus
    cancel_pointer(operator, areas, views)
    operator.refused_press = False
    canvas_focus.keys_released(getattr(operator, "window_pointer", None))   # Their key-ups go elsewhere.
    for area in areas:
        state = views.get(area.session_uid)
        if state is not None:
            canvas_focus.cancel_arm(state)


def requests(operator, areas, views, is_chat):
    """An explicit blur wins over a pending focus request from the same draw."""
    focused, blur, present = None, False, set()
    for area in areas:
        state = views.get(area.session_uid, {})
        if state.pop("overlay_release_intercepted", False):
            operator.dragging = operator.refused_press = False   # That release ended the gesture (a refused one too).
            pending = getattr(operator, "pending_click", None)
            if pending and pending[3] == area.session_uid:
                cancel_click(operator, areas, views)
        changed = state.pop("focus_request", False)
        blur |= state.pop("blur_request", False)
        if not is_chat(area):
            chat_selection.blur(state)
            state.pop("focused", None)
        else:
            present.add(area.session_uid)
            if changed:
                focused = area
    pending = getattr(operator, "pending_click", None)
    if pending and areas and pending[3] not in present:
        cancel_click(operator, areas, views)
    if areas and operator.focused_area is not None and operator.focused_area not in present:
        operator.release_keyboard(areas)
    if blur or focused:
        cancel_pointer(operator, areas, views)
        operator.release_keyboard(areas)
    if focused and not blur:
        focus_composer(operator, areas, views, focused)
        focused.tag_redraw()


def target(operator, areas, views, is_chat, event, get_controller):
    """Resolve an event against current geometry and focus in this window."""
    chats = [area for area in areas if is_chat(area)]
    pointer = next((area for area in chats if under_pointer(area, event)), None)
    popup = None
    for area in chats:
        state = views.get(area.session_uid, {})
        if picker := state.get("popover"):
            controller = get_controller()
            if picker["session"] == controller.state["id"] and picker["connection"] == controller.selection_connection_id:
                popup = area
                break
            from .chat_cover_input import close_popover
            close_popover(state)   # Still on screen until the redraw: a cover.
            area.tag_redraw()
    mouse = pointer_event(event)
    release = event.type == 'LEFTMOUSE' and event.value == 'RELEASE'
    if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
        end_draft_drag(areas, views, commit=False)   # A release another modal took (the Sessions rail) left it held.
        cancel_click(operator, areas, views)
        operator.release_keyboard(areas)   # A click in the composer below takes it back.
        if popup and not under_pointer(window_region(popup), event):
            from .chat_cover_input import keep_closed, painted_popover
            closing = views[popup.session_uid]
            closing.pop("popover", None)
            keep_closed(closing, painted_popover(closing))   # Still on screen until the redraw: a cover.
            popup.tag_redraw()
            popup = None
    if pointer is None and (moves_focus(event.type, event.value) or sent_away(operator, event, areas, is_chat)):
        operator.release_keyboard(areas)
    if not mouse and popup:
        return popup, pointer, False, False
    if pointer is None and (follows_pointer(event.type) or moves_focus(event.type, event.value)):
        return None, pointer, False, False

    capture, transcript, selection = None, None, None
    for area in chats:
        state = views.get(area.session_uid, {})
        if not state.get("transcript_focus"):
            continue
        transcript = area
        region = window_region(area)
        selection = chat_selection.active(state, session=get_controller().state["id"])
        if not region or state.get("hit_region") != (region.width, region.height):
            # Wait for the next draw to validate the layout. Old hit geometry cannot move a caret.
            if release and _finish_transcript_drag(area, state):
                cancel_click(operator, areas, views)
            selection = None
        if selection and selection.dragging:
            capture = area
        elif selection is None:
            pending = operator.pending_click
            if pending and pending[1] == "url" and pending[3] == area.session_uid:
                cancel_click(operator, areas, views)

    if mouse:
        if not popup and (release or event.type == 'MOUSEMOVE') and capture:
            return capture, pointer, True, True
        if release and operator.pending_click:
            owner = next((a for a in chats if a.session_uid == operator.pending_click[3]), None)
            if owner:
                return owner, pointer, True, False
            cancel_click(operator, areas, views)
        return pointer, pointer, False, transcript is not None

    focused = next((area for area in chats if area.session_uid == operator.focused_area), None)
    if focused:
        return focused, pointer, False, False
    if transcript:
        # Only current ranges may redirect clipboard gestures away from the pointer.
        if selection and (composer_keys.clipboard_action(event) or event.type == 'ESC'):
            return transcript, pointer, False, True
        # With no range to copy, only chat under the pointer still needs draft protection.
        return None, pointer, False, pointer is not None or event.type == 'ESC'
    return pointer, pointer, False, False


def readonly_key(event, window_manager, over_chat):
    """Keep composer aliases and native Console bindings out of a read-only transcript."""
    if event.type in composer_ime.EVENTS or event.type == 'TEXTINPUT':
        return over_chat
    if event.value != 'PRESS':
        return False
    if composer_keys.clipboard_action(event) or event.type == 'RIGHTMOUSE':
        return True
    if not over_chat:
        return False
    if bound(event, window_manager, "Console", prefix="console."):
        return True
    action = composer_keys.lookup(event)
    if action and action[0] in {"undo", "redo"}:
        return False   # No draft edit is active. Blender owns its Undo bindings.
    return edits_field(event) or composer_input.takes_off_chat(event)
