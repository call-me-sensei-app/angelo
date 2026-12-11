# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Actions the chat puts under **+ > This chat** when a whole band cannot fit or individual controls fold.

Whole bands (usage meter, history strip, reconnect row, Changes and standing-consent pills) move here when
``chat_layout.transcript_reserve`` omits them; individually omitted or clipped pending-message controls and
composer-tray status/attachment actions move here when only part of a tray fits. Shielded actions keep their
own action name so native consent (``grant_guard.SHIELDED``) and cover handling apply unchanged.
"""

import os

from . import chat_destinations, chat_history, chat_pending, grant_guard
from .ui_text import iface_, join, list_join

PREVIEW_SCAN, PREVIEW_CHARS, PREVIEW_LINE, DIFF_SCAN, MAX_NAMES = 512, 120, 60, 4096, 3
# Pending previews inspect at most PREVIEW_SCAN chars (and DIFF_SCAN chars when disambiguating duplicate
# previews) so resizing never wraps full prompts; identifying text past those limits falls back to #N (+ filenames).


def _row(label, action, value=None, subtitle="", *, identify=""):
    shielded = action in grant_guard.SHIELDED
    return dict(kind="row", label=label, translate=False,
                action=action if shielded else "popup_add_composer",
                value=value if shielded else (action, value),
                section=chat_destinations.THIS_CHAT, placement="grid", lead=True, feature="", glyph="",
                subtitle=subtitle, shown_subtitle=True, value_line=bool(subtitle), identify=identify)


def rows(view, state, controller, width):
    """Menu rows with the same action and value as the band or control that normally draws them."""
    overflow = state.get("band_overflow") or {}
    found = []
    if overflow.get("usage"):
        found.append(_row(iface_("Usage"), "usage"))
    if overflow.get("history"):
        found.extend(_row(iface_(label), "history", value)
                     for label, value, enabled in chat_history.controls(state) if enabled)
    if reconnect := overflow.get("reconnect"):
        from . import chat_reconnect
        found.extend(_row(label, action, value) for label, action, value in chat_reconnect.actions(reconnect))
    if consent := overflow.get("consent"):
        found.append(_row(iface_("Turn off"), "script_standing_off", consent[1], consent[0]))
    if overflow.get("changes"):
        found.append(_row(iface_("Scene Changes", "Operator"), "changes"))
    if "pending_shown" in overflow:
        found.extend(_pending(controller, overflow["pending_shown"]))
    elif overflow.get("pending"):
        found.extend(_pending(controller))
    if "tray_shown" in overflow:
        found.extend(_tray(controller, overflow["tray_shown"]))
    return found


def _clip(text, limit, more=False):
    if len(text) <= limit:
        return text + (" …" if more and text else "")
    cut = text[:limit].rstrip()
    if " " in cut and cut.rfind(" ") >= limit // 2:
        cut = cut[:cut.rfind(" ")].rstrip()
    return cut + " …"


def _ref_names(item):
    names = [str(ref.get("name") or os.path.basename(str(ref.get("path", "")))).strip()
             for ref in (getattr(item, "references", ()) or ())]
    names = [name for name in names if name]
    if not names:
        return ""
    if len(names) <= MAX_NAMES:
        return list_join(names)
    from . import chat_add_draw
    return list_join(names[:MAX_NAMES] + [iface_(chat_add_draw.MORE_COUNT, count=len(names) - MAX_NAMES)])


def _pending_body(item):
    if item.host:
        return iface_(item.label), ""
    from .external_transcript import unframed
    raw = unframed(item.text) if item.text.strip() else ""
    names = _ref_names(item)
    if not raw:
        picture = iface_(chat_pending.PICTURE)
        return (join([picture, names]) if names else picture), ""
    chunk = raw[:PREVIEW_SCAN]
    lines = [" ".join(part.split()) for part in chunk.splitlines()]
    lines = [line for line in lines if line]
    if not lines:   # Leading whitespace past PREVIEW_SCAN: fall back to queue position (+ attachment names).
        return names, raw
    if len(lines) >= 2:
        body = join([_clip(lines[0], PREVIEW_LINE),
                     _clip(lines[1], PREVIEW_LINE, len(lines) > 2 or len(raw) > PREVIEW_SCAN)])
    else:
        body = _clip(lines[0], PREVIEW_CHARS, len(raw) > PREVIEW_SCAN)
    return (join([body, names]) if names else body), raw


def _differing_tail(text, others):
    head = " ".join(text[:DIFF_SCAN].split())
    best = 0
    for other in others:
        other_head = " ".join(other[:DIFF_SCAN].split())
        index = 0
        limit = min(len(head), len(other_head))
        while index < limit and head[index] == other_head[index]:
            index += 1
        best = max(best, index)
    if best >= len(head):
        return ""
    start = head.rfind(" ", 0, best) + 1 if best > 0 else 0
    return "… " + _clip(head[start:], 48, len(text) > DIFF_SCAN)


def _pending(controller, shown=()):
    items = controller.inbox.items()
    if not items:
        return
    entries = []
    for position, item in enumerate(items, 1):
        actions = [entry for entry in chat_pending.item_actions(controller, item)
                   if (entry[1], entry[2]) not in shown]
        if actions:
            body, raw = _pending_body(item)
            entries.append((position, actions, body, raw))
    counts = {}
    for _, _, body, _ in entries:
        counts[body] = counts.get(body, 0) + 1
    for position, actions, body, raw in entries:
        context = body
        if counts[body] > 1 and raw:
            peers = [other_raw for other_pos, _, other_body, other_raw in entries
                     if other_pos != position and other_body == body and other_raw]
            if tail := _differing_tail(raw, peers):
                context = join([body, tail]) if body else tail
        tag = "#%d" % position
        preview = join([tag, context]) if context else tag
        for label, action, value in actions:
            yield _row(label, action, value, preview, identify=tag)


def _tray(controller, shown):
    from . import chat_composer, chat_goal, chat_guard, chosen_tools, learn_chip, planning_card
    goal = chat_guard.call("The goal chip", chat_goal.chip_parts, controller, default=None)
    if goal is not None:
        title = goal["title"]
        if ("goal", None) not in shown:
            yield _row(iface_("Goal", "Angelo"), "goal", None, title)
        for label, action in goal["buttons"]:
            if ("goal_action", action) not in shown:
                yield _row(label, "goal_action", action, title)
        close = goal["close"]
        if ("goal_action", close) not in shown:
            label = (iface_("Stop goal") if close == "stop"
                     else iface_("Remove") if close == "discard" else iface_("Dismiss"))
            yield _row(label, "goal_action", close, title)
    plan = chat_guard.call("The plan chip", planning_card.chip_parts, controller, default=None)
    if plan is not None:
        title, buttons, close, close_value = plan
        for label, action, value in buttons:
            if (action, value) not in shown:
                yield _row(label, action, value, title)
        if (close, close_value) not in shown:
            label = iface_("Stop") if close == planning_card.CHIP + "_stop" else iface_("Dismiss")
            yield _row(label, close, close_value, title)
    learn = chat_guard.call("The learn chip", learn_chip.chip_parts, controller, default=None)
    if learn is not None:
        title = learn["title"]
        if ("learn_chip_open", None) not in shown:
            yield _row(iface_(learn_chip.OPEN_OPTIONS), "learn_chip_open", None, title)
        for label, action, value, _tip in learn["buttons"]:
            if (action, value) not in shown:
                yield _row(label, action, value, title)
        if ("learn_chip_off", None) not in shown:
            yield _row(iface_(learn_chip.TURN_OFF), "learn_chip_off", None, title)
    store = getattr(controller, "references", None)
    for index, item in enumerate(getattr(controller, "attachments", ()) or ()):
        problem = store.problem(item) if store is not None and hasattr(store, "problem") else None
        if not problem and str(item.get("mime", "")).startswith("image/") and ("open_reference", index) not in shown:
            yield _row(iface_(chat_composer.LABELS["open_reference"]), "open_reference", index, item["name"])
        if ("remove_reference", index) not in shown:
            yield _row(iface_(chat_composer.LABELS["remove_reference"]), "remove_reference", index, item["name"])
    for index, item in enumerate(getattr(controller, "chosen_tools", ()) or ()):
        if ("remove_chosen", index) not in shown:
            label, _ = chosen_tools.chip(item)
            yield _row(iface_(chat_composer.LABELS["remove_chosen"]), "remove_chosen", index, label)


def has_identifier(text, tag):
    """Whether drawn text (visual or logical, LTR or RTL) displays the complete queue identifier ``tag``."""
    from . import rtl_text
    if not text or not isinstance(tag, str) or not tag:
        return False
    logical = rtl_text.strip_isolates(rtl_text.to_logical(text))
    start = 0
    while (pos := logical.find(tag, start)) != -1:
        before = logical[pos - 1] if pos > 0 else ""
        after = logical[pos + len(tag):pos + len(tag) + 1]
        if (not before or before.isspace() or before in "·•|,:;-([") and not after.isdigit():
            return True
        start = pos + 1
    return False


def identify_line(value, tag, measure_line, room):
    """Elide an identifying preview to ``room`` while preserving the complete queue identifier ``tag``."""
    from . import canvas_rtl
    choice = canvas_rtl.elide(value, measure_line, room) if value else ""
    if has_identifier(choice, tag):
        return choice
    return tag if tag and measure_line(tag) <= room else choice


def inline_identify(title, tag, measure_line, room):
    """Fit a compact action label and complete queue identifier ``tag`` together on one line within ``room``."""
    from . import canvas_rtl, chat_add_layout, rtl_text, text_layout
    if not tag or measure_line(tag) > room:
        return canvas_rtl.elide(title, measure_line, room)
    full = chat_add_layout.joined(title, tag)
    if measure_line(full) <= room:
        return full
    sep = " · " if measure_line(chat_add_layout.joined("M…", tag)) <= room else " "
    rtl = rtl_text.is_visual(title) or rtl_text.has_rtl(title) or rtl_text.source_record(title) is not None
    logical, literals = rtl_text.logical_for_cut(title) if rtl else (title, None)

    def combine(prefix, *, remember=False):
        if rtl:
            part = rtl_text.cut_visual(prefix, literals, suffix="…", remember=remember, own=not remember)
            src = rtl_text.join_sources(map(rtl_text.inline_source, (part, tag)), sep)
            return rtl_text.display_visual(*src, own=True)
        return "%s…%s%s" % (prefix.rstrip(), sep, tag)

    lead = len(logical) - len(logical.lstrip(rtl_text._MARKS))
    keep = canvas_rtl._longest(
        lead + 1, len(logical) - 1,
        lambda end: measure_line(combine(logical[:text_layout.cluster_cut(logical, end, lead, keep_first=False)])) <= room)
    if keep is not None:
        end = text_layout.cluster_cut(logical, keep, lead, keep_first=False)
        if end > lead:
            return combine(logical[:end], remember=True)
    return canvas_rtl.elide(title, measure_line, room)


def row_text_y(rh, title_count, sub_count, title_line=15, line=14):
    """``(title_top, sub_top, text_top, text_bottom)`` relative to a list row's ``ry``."""
    if not sub_count:
        title_top = rh / 2 + max(0, title_count - 1) * title_line / 2 - 5
        return title_top, title_top, title_top + 13, title_top - title_line * max(0, title_count - 1) - 2
    if title_count == 1 and sub_count == 1 and rh < 46:
        pad = max(0.0, (rh - 31) / 2)
        text_top = rh - pad
        title_top = text_top - 13
        sub_top = title_top - 15
        return title_top, sub_top, text_top, sub_top - 2
    title_top = rh - 21
    sub_top = rh - 37 - title_line * max(0, title_count - 1)
    return title_top, sub_top, rh - 8, sub_top - line * (sub_count - 1) - 2


def compact_search_row(row, title, text, measure_title, measure_sub, avail, max_height, base_height):
    """Compact an identifying search/list row so its action label and queue id fit whole inside ``max_height``."""
    from . import canvas_rtl
    tag = row.get("identify")
    if max_height >= 31:
        t_line = canvas_rtl.elide(title, measure_title, avail)
        s_line = identify_line(text, tag, measure_sub, avail)
        row.update(title_lines=[t_line], elided=t_line != title, subtitle_lines=[s_line],
                   subtitle_elided=s_line != text, inline_identify=False,
                   height=max(31, min(base_height, max_height)))
    elif max_height >= 16:
        one = inline_identify(title, tag, measure_title, avail)
        row.update(title_lines=[one], elided=True, subtitle_lines=[], subtitle_elided=True,
                   inline_identify=True, height=max(16, min(base_height, max_height)))
