# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a step row carries under its title, sized (``height``) and drawn (``draw``) for ``chat_rows``.

From the top: one line that says what the step left (``line``), a how-to card (``learn_rows``), the opened details,
and at the bottom a Media Studio picture (``studio_chat``) or a Generation Flow or job card (``chat_cards``).

The line (2.2.0 UI/UX audit RA-2..RA-4): a file Angelo brought into the scene says where it went, a picture with its
thumbnail ("Packed in this file as image “front”"), a model with its collection and a Show link that selects it and
frames it in the 3D Viewport (``show``); a step the script confinement refused says why, in the words the person's
row headline uses (``activity_text.refusal``), so the person reads the reason the agent reads. Draw-safe: a picture
comes ready from ``studio_tile_previews`` or the kind's icon stands in.
"""

from . import ui_tokens as tk
from .legacy_names import current_tool_name
from .ui_text import iface_, n_

SHOW = "show_brought_in"
LINE = 34          # The "what came in" line: a thumbnail and one line of text.
THUMB = 26
PICTURE = n_("Packed in this file as image “{name}”")
MODEL = n_("In the new collection “{collection}”")
SHOW_TIP = n_("Select what came in and center the view on it")
MAX_SHOWN = 64     # Objects a Show selects (a model's result lists at most this many anyway).


def line(message, width, size):
    """The payload of a step's line, or None: ``{"text", "thumb"?, "show"?}`` for a file brought in, ``{"reason":
    rows}`` for a refused step. Reads only the message (and, for a picture's thumbnail, the chat's own record)."""
    from . import activity_text
    from .chat_titles import happened
    result = message.get("result") if isinstance(message.get("result"), dict) else {}
    if message.get("role") != "activity":
        return None
    if current_tool_name(message.get("tool")) == "angelo_attachment_file" and happened(message):
        if result.get("image"):
            return {"text": iface_(PICTURE, name=str(result["image"])[:120]), "thumb": _snapshot(message)}
        if result.get("objects") and result.get("collection"):
            names = tuple(str(name) for name in result["objects"][:MAX_SHOWN] if name)
            return {"text": iface_(MODEL, collection=str(result["collection"])[:120]), "show": names}
        return None
    if activity_text.step_status(message) == "failed" and result.get("error"):
        reason = None
        recovery = None
        if current_tool_name(message.get("tool")) in {"angelo_attachment_file", "angelo_team_library_import"}:
            from .one_file_feedback import activity_reason
            reason = activity_reason(result)
            native = result.get("native_import")
            if isinstance(native, dict) and native.get("transaction"):
                from . import ui
                from .one_file_checkpoint import activity_recovery
                recovery = activity_recovery(ui._controller, native)
        from . import chat_rows_v320
        reason = reason or activity_text.refusal(result["error"]) or chat_rows_v320.priority_error(result["error"])
        if reason:
            from .chat_rows import INDENT
            view = _view()
            return {"reason": tuple(view.wrap(reason, max(40, width - 72 - INDENT), size - 1, view._font)),
                    "recovery": recovery}
    from . import chat_rows_v320
    return chat_rows_v320.activity_receipt(result)


def line_size(payload, row_line_height):
    """The line's height: a picture's or a model's line, or the refusal's wrapped rows."""
    if payload is None:
        return 0
    if "reason" in payload:
        return (len(payload["reason"]) + bool(payload.get("recovery"))) * row_line_height + 4
    return LINE


def _snapshot(message):
    """The attached picture's own snapshot, drawn as the line's thumbnail; None for a folder's file or when gone."""
    reference = (message.get("arguments") or {}).get("reference")
    if not reference:
        return None
    try:
        from . import attachment_file, ui
        record = attachment_file.attached(ui._controller, reference) if ui._controller is not None else None
    except Exception:   # noqa: BLE001 - no chat or no record: the kind's icon stands in.
        return None
    return record.get("path") if record else None


def _view():
    from . import chat_view
    return chat_view


def height(message, role, identity, expanded, width, size, line_height, state):
    """``(message, extra height)``: the row's message with what its under-parts need, and their height."""
    from . import chat_cards, learn_rows
    from .studio_chat import has_preview
    view = _view()
    extra = 196 if has_preview(message) else 0
    card_height = chat_cards.attached_height(message, width - 32, view._flow_wrap, line_height, state)
    if card_height:  # A Generation Flow run or a background job, below its row.
        message = dict(message, _flow_card=card_height)
        extra += card_height + 12
    if extra:  # A row with its own card or picture is never folded away (group_blocks).
        message = dict(message, _attached=True)
    payload = line(message, width, size) if role == "activity" else None
    if payload is not None:
        message = dict(message, _line=payload)
        if payload.get("recovery"):
            message["_attached"] = True
        extra += line_size(payload, line_height)
    return learn_rows.under(message, role, identity, expanded, width, size, line_height, extra)


def draw(view, message, rows, block_height, top, bottom, width, size, line_height, state, role, indent):
    from . import chat_cards, learn_rows
    from .chat_rows import ROW, _fill
    from .studio_chat import has_preview, draw_preview
    preview_height = 196 if has_preview(message) else 0
    if preview_height:
        draw_preview(message, (28 + indent, bottom + 12, min(320, width - 56 - indent), 180))
    if message.get("_flow_card"):  # Below the expandable detail rows, like a Studio preview.
        chat_cards.draw_attached(message, state, 16, bottom + 12 + message["_flow_card"], width - 32, view._flow_wrap,
                                 line_height)
        preview_height += message["_flow_card"] + 12
    said = _draw_line(view, message.get("_line"), 16 + indent + 24, top - ROW, width - 16, size, line_height, state)
    learned = learn_rows.draw_under(view, message, 16 + indent + 8, top - ROW - 2 - said, width, state, indent) + said
    if rows:
        _fill(16 + indent + 8, bottom + 12 + preview_height, width - 40 - indent,
              block_height - ROW - 8 - preview_height - learned, tk.DETAIL_FILL, 8)
        y = top - ROW - 18 - learned
        for value, _ in rows:
            view.text(value.rstrip(), 36 + indent, y, size - 1, tk.MUTED, view._mono if role == "activity" else view._font)
            y -= line_height


def _draw_line(view, payload, x, top, right, size, row_line_height, state):
    """The line under a step's title, from ``x`` (the title's own start) to ``right``; returns its height."""
    if payload is None:
        return 0
    if "reason" in payload:   # Under the title, as the title's own continuation: muted, wrapped.
        y = top - size + 2
        for value, _ in payload["reason"]:
            view.text(value.rstrip(), x, y, size - 1, tk.MUTED, view._font)
            y -= row_line_height
        if recovery := payload.get("recovery"):
            label = iface_("Restore")
            view.text(label, x, y, size - 1, tk.TEAL, view._font)
            state["hits"].append(((x, y - 4, view.measure(label, size - 1) + 8, row_line_height),
                                  "recover_one_file", recovery))
        return line_size(payload, row_line_height)
    from . import canvas_controls
    from .chat_rows import kind_icon
    y = top - LINE + (LINE - THUMB) / 2
    view.shape(x, y, THUMB, THUMB, tk.PANEL_HOVER, 5)
    drawn = False
    if payload.get("thumb"):
        from .studio_media_tiles import picture
        drawn = picture(payload["thumb"], (x + 1, y + 1, THUMB - 2, THUMB - 2))
    if not drawn:   # A model, a folder's file, or a picture still being prepared: the kind's icon.
        kind_icon("create" if payload.get("show") else "look", x + THUMB / 2, y + THUMB / 2, tk.MUTED)
    end = right
    if payload.get("show"):
        label = iface_("Show")
        width = view.measure(label, size - 1) + 16
        end = right - width
        view.text(label, end + 8, y + THUMB / 2 - (size - 1) * 0.36, size - 1, tk.TEAL)
        state["hits"].append(((end, y, width, THUMB), SHOW, payload["show"]))
        canvas_controls.label(state, SHOW, payload["show"], iface_(SHOW_TIP))
    text = view.elide_name(payload["text"], max(20, end - x - THUMB - 18), size - 1)   # Never drops the name.
    view.text(text, x + THUMB + 10, y + THUMB / 2 - (size - 1) * 0.36, size - 1, tk.MUTED)
    return LINE


def show(context, names):
    """Show: select the objects a model brought in (those still in this view layer) and frame them in a 3D Viewport
    of the chat's window; nothing when none is left. Never an Undo step of its own, as a click in the Outliner."""
    import bpy
    from . import live_windows
    layer = context.view_layer
    found = [layer.objects.get(name) for name in names[:MAX_SHOWN]]
    found = [obj for obj in found if obj is not None and obj.visible_get()]
    if not found:
        return False
    for obj in layer.objects:
        if obj.select_get():
            obj.select_set(False)
    for obj in found:
        obj.select_set(True)
    layer.objects.active = found[0]
    if context.mode != 'OBJECT':   # Framing in Edit or Sculpt mode would frame what that mode has selected.
        return True
    for area in live_windows.areas(context.window):
        if area.type == 'VIEW_3D':
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if region is not None:
                with context.temp_override(window=context.window, area=area, region=region):
                    bpy.ops.view3d.view_selected()
                area.tag_redraw()
                break
    return True
