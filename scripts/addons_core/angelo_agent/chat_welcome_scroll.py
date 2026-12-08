# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The empty chat's welcome inside its room (``chat_welcome.draw_empty``): drawn only between the composer and the
header (a scissor as the backstop), its hits clipped to that room, and scrolled there by the wheel and trackpad when
it is taller than the room even after its fit (uiux CW-5). Every control stays a Tab stop: one scrolled out of the room
is a stop the pointer can't reach (``focus_only``), and Tab to it scrolls it in (``revealed``, the shared
``scroll_reveal``; 2.2.0 review W-M1). With nothing connected, a chat too short for the welcome's first control
shrinks the composer to its toolbar (``composer_gives_way``, review W-S1)."""

from contextlib import nullcontext

from . import canvas_focus, chat_hit_testing, scroll_reveal

CEILING_GAP = 40   # From the header's bottom (its token row) down to the welcome heading's first baseline.
MIN_ROOM = 72   # The welcome's least room: its heading's line and one Connect option or example.
COMPOSER_TOOLBAR = 64   # The composer as its toolbar row alone (+ and Send at ``chat_layout`` toolbar_y 42).


def clip(view, rect):
    """``with clip(view, rect):`` draws only inside ``rect`` (the scoped clip every surface uses, ``scissor_rect.clip``:
    an empty room draws nothing and the caller's own clip comes back after). A surface without a scissor (the layout
    tests') draws unclipped. 2.2.0 review: writing the scissor directly turned a zero-height room into no clip at all on
    Metal and left the caller's scissor test off."""
    scissor = getattr(view, "_scissor", None)
    if scissor is None:
        return nullcontext()
    from . import scissor_rect
    return scissor_rect.clip(*scissor(*rect))


def composer_gives_way(height, floor):
    """Whether the composer shrinks to its toolbar row (``COMPOSER_TOOLBAR``) while nothing is connected (its field is
    dimmed; only + and Send act): where the welcome's room between it (``floor``) and the chat's top (``height``)
    is under ``MIN_ROOM``. 2.2.0 review W-S1: at 1024 x 700 and Resolution Scale 4 the room was about zero and the
    Connect options never showed."""
    return height - CEILING_GAP - floor < MIN_ROOM


def first_baseline(height, floor, heading):
    """The heading's first baseline: ``CEILING_GAP`` under the chat's top (``height``), or, in a room too short for
    that gap, as high as the heading still fits under the top, never under the room's floor (2.2.0: at 1024 x 700 and
    Resolution Scale 4 the room was 25 units and the gap put the heading below it, so nothing of the welcome showed;
    the rest is a scroll or a Tab away)."""
    return max(height - CEILING_GAP, min(floor + 2, height - heading))


def first_sentence(line):
    """``line``'s first sentence, whole (the welcome's subtitle where it has no room for both; review W-S2: it was
    elided mid-sentence with no way to read the rest). Arabic catalogue text is visual: read, cut and put back."""
    from . import rtl_text
    from .chat_composer import sentence_ends
    visual = rtl_text.is_visual(line)
    logical = rtl_text.to_logical(line) if visual else line
    ends = sentence_ends(logical)
    if not ends or ends[0] >= len(logical.rstrip()):
        return line
    first = logical[:ends[0]].rstrip()
    return rtl_text.to_visual(first) if visual else first


def revealed(state, offset, overflow, viewport, content=None, edge=8):
    """The welcome's scroll with the keyboard's focus wholly in the room (``scroll_reveal.reveal`` over the last
    draw's plan, ``keep``), else ``offset``. A different welcome (``content``: connected or not, its card, a team's
    line) starts at its top: the scroll of the one before is not this one's."""
    if state.get("welcome_content", content) != content:
        offset, state["welcome_plan"] = 0, None
    state["welcome_content"] = content
    plan, focus = state.get("welcome_plan"), state.get("focus")
    if not plan or focus is None or not overflow:
        return offset
    if plan["focus"] == focus and plan["rect"] == viewport and plan.get("reveal") != focus:
        return offset
    return band_scroll(plan, focus, offset, overflow, viewport[3], edge)


def band_scroll(plan, focus, offset, overflow, height, edge):
    """Bring the target into its scroll band, reducing the focus ring's margin as the room shrinks."""
    target = next((rect for rect, action, value in plan["hits"] if (action, value) == focus), None)
    if target is None:
        return offset
    edge = min(edge, max(0, (height - target[3]) / 2))
    return scroll_reveal.reveal(dict(plan, max_scroll=overflow), focus, offset, height, edge)


def keep(state, drawn, viewport, offset, *, plan_key="welcome_plan"):
    """Keep a band's content order and whole rects for focus reveal, and publish its clipped hits for activation."""
    plan, kept, out = [], [], state.setdefault("focus_only", [])
    for rect, action, value in drawn:
        x, y, w, h = rect
        if 0 < h <= viewport[3] and x < viewport[0] + viewport[2] and x + w > viewport[0]:
            plan.append(((x, y - viewport[1], w, h), action, value))
            if clipped := chat_hit_testing.clip_rect(rect, viewport):
                kept.append((clipped, action, value))
            else:
                out.append((rect, action, value))
    if plan_key == "welcome_plan":
        state["welcome_offset"] = offset
    gen_key = "welcome_scroll_gen" if plan_key == "welcome_plan" else "chip_scroll_gen"
    state[plan_key] = {"hits": plan, "scroll": offset, "drawn_scroll": offset, "gen": state.get(gen_key, 0),
                       "focus": state.get("focus"), "rect": viewport}
    return kept


def tab_order(state, hits):
    """Order the chat's bands once per key, using each scrolling band's content order."""
    welcome, chips = state.get("welcome_plan"), state.get("chip_tray")
    viewport = state.get("message_viewport")
    if not (welcome or chips or viewport or state.get("chip_hits")):
        return None
    available = {(hit[1], hit[2]): hit for hit in reversed([*hits, *state.get("focus_only", ())])}

    def band(planned):
        return [available.pop(key) for key in canvas_focus.focus_order(planned, drawn=True) if key in available]

    welcome_hits = band(welcome["hits"]) if welcome else []
    chip_hits = band(chips["hits"] if chips else state.get("chip_hits", ()))
    transcript = list(state.get("transcript_reach", ()))
    for _, action, value in transcript:
        available.pop((action, value), None)
    header, pending, footer = [], [], []
    for hit in available.values():
        (_, y, _, h), action, _ = hit
        if action in {"usage", "history"}:
            header.append(hit)
        elif viewport and viewport[1] <= y + h / 2 < viewport[1] + viewport[3]:
            transcript.append(hit)
        elif action.startswith("pending_"):
            pending.append(hit)
        else:
            footer.append(hit)

    def reading_order(group):
        by_key = {(hit[1], hit[2]): hit for hit in reversed(group)}
        return [by_key[key] for key in canvas_focus.focus_order(group)]

    pills = [hit for hit in footer if hit[1] in {"changes", "script_standing_off"}]
    toolbar = [hit for hit in footer if hit[1] not in {"changes", "script_standing_off"}]
    return (reading_order(header) + reading_order(transcript) + reading_order(pending) + welcome_hits
            + reading_order(pills) + chip_hits + reading_order(toolbar))


def _transcript_state(state):
    return (state.get("history_scroll", 0), state.get("history_start"),
            state.get("history_transition"), state.get("transcript_scroll_gen", 0))


def _band_of(state, key):
    if key is None:
        return None, None
    for name in ("welcome_plan", "chip_tray"):
        plan = state.get(name)
        if plan and any((action, value) == key for _, action, value in plan["hits"]):
            return name, plan
    if any((action, value) == key for _, action, value in state.get("transcript_reach", ())):
        return "transcript", state.get("transcript_drawn")
    return None, None


def _focused_band(state):
    name, plan = _band_of(state, state.get("focus"))
    return (name, plan) if name in ("welcome_plan", "chip_tray") else (None, None)


def band_scroll_state(state, key):
    """``(band, drawn, current)`` for ``key``'s scrolling band, or None when it is not in one."""
    name, plan = _band_of(state, key)
    if name is None or plan is None:
        return None
    if name == "transcript":
        return name, plan, _transcript_state(state)
    if name == "welcome_plan":
        current = (state.get("welcome_offset", plan["scroll"]),
                   state.get("welcome_scroll_gen", plan.get("gen", 0)))
    else:
        current = (plan["scroll"], state.get("chip_scroll_gen", plan.get("gen", 0)))
    drawn = (plan.get("drawn_scroll", plan["scroll"]), plan.get("gen", 0))
    return name, drawn, current


def cancel_band_arm(state, band_name):
    """Cancel an armed activation when its owning band scrolls before release."""
    if state.get("armed") is not None and _band_of(state, state["armed"])[0] == band_name:
        canvas_focus.cancel_arm(state)


def activation_hits(state, hits):
    """A scroll or page change invalidates the focused band's old geometry until its new frame paints."""
    info = band_scroll_state(state, state.get("focus"))
    if info is not None and info[1] != info[2]:
        return [hit for hit in hits if (hit[1], hit[2]) != state["focus"]]
    return hits


def focus_redraw(state, redraw):
    """A band owns the reveal of its focused control. The transcript callback handles every other reveal."""
    def after_focus():
        _, plan = _focused_band(state)
        if plan is not None:
            state.pop("reveal_by", None)
            plan["reveal"] = state["focus"]
        redraw()
    return after_focus


def handle(event, state, area, x, y, scale=1.0):
    """The wheel and trackpad over a welcome that doesn't fit its room (``draw_empty``): it scrolls inside it. True
    when it took the event."""
    from . import scroll_input
    overflow, viewport = state.get("welcome_overflow", 0), state.get("welcome_viewport")
    if not overflow or not viewport or event.type not in scroll_input.SCROLL_EVENTS:
        return False
    if not (viewport[0] <= x <= viewport[0] + viewport[2] and viewport[1] <= y <= viewport[1] + viewport[3]):
        return False
    delta = scroll_input.view_up(event, 66, scale)   # The view moving up shows what is above: toward the top.
    if plan := state.get("welcome_plan"):
        plan.pop("reveal", None)
    old = state.get("welcome_offset", 0)
    new = max(0, min(overflow, old - delta))
    state["welcome_offset"] = new
    if new != old:
        state["welcome_scroll_gen"] = state.get("welcome_scroll_gen", 0) + 1
        cancel_band_arm(state, "welcome_plan")
    area.tag_redraw()
    return True
