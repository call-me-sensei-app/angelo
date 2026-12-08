# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live picker dismissal ownership and identity-based option-hit invalidation (split from ``ui_kit_select``: 500-line
rule, which re-exports these helpers for hosts and ``card_kit``).

Dismissal ownership lives in ``UiState.live_selects`` keyed by picker identity (``card_kit_fit.list_key``) so a picker
owns Escape/Tab/click-away immediately on open before its first draw, keeps ownership after any card action only while
that same picker remains open, and releases ownership at once when closed while painted ``Plan.covers`` stay intact
independently until redraw. Option hits are retired by picker identity (``hit.select_key``), never "the last list".
"""


def _spec_open(spec):
    probe = spec.get("is_open") if spec else None
    return bool(probe()) if callable(probe) else None


def _spec_available(spec):
    probe = spec.get("available") if spec else None
    return bool(probe()) if callable(probe) else None


def _plan_open_list(plan):
    if plan is None:
        return []
    painted = list(getattr(plan, "open_selects", None) or ())
    return painted if painted else ([plan.open_select] if getattr(plan, "open_select", None) is not None else [])


def _plan_hidden_list(plan):
    if plan is None:
        return []
    hidden = list(getattr(plan, "hidden_selects", None) or ())
    return hidden if hidden else ([plan.hidden_select] if getattr(plan, "hidden_select", None) is not None else [])


def _plan_extra_open(plan, existing_keys):
    """Painted custom pickers without a ``select_popover`` entry (e.g. Setup's language grid)."""
    out = []
    for key, spec in (getattr(plan, "selects", None) or {}).items():
        if key not in existing_keys and spec.get("custom_open") and _spec_available(spec) is not False and _spec_open(spec):
            out.append(spec)
    return out


def _set_plan_selects(plan, painted, hidden):
    if plan is None:
        return
    plan.open_selects, plan.open_select = painted, (painted[-1] if painted else None)
    plan.hidden_selects, plan.hidden_select = hidden, (hidden[-1] if (not painted and hidden) else None)


def sync_plan_selects(plan, ui):
    """Sync live picker dismissal ownership on ``ui`` from a freshly laid-out ``plan``."""
    if ui is None or plan is None:
        return
    live = {info["key"]: info for info in _plan_hidden_list(plan) + _plan_open_list(plan)
            if _spec_available(info) is not False}
    for spec in _plan_extra_open(plan, live):
        live[spec["key"]] = spec
    ui.live_selects = live or None


def live_specs(plan, ui):
    """Ordered list of currently live picker specs (dismissal ownership, topmost last)."""
    live = getattr(ui, "live_selects", None) if ui is not None else None
    if live:
        return [spec for spec in live.values() if _spec_available(spec) is not False]
    base = [info for info in _plan_hidden_list(plan) + _plan_open_list(plan) if _spec_available(info) is not False]
    return base + _plan_extra_open(plan, {info["key"] for info in base})


def has_live_popover(plan, ui):
    """Whether any picker owns dismissal now (drawn, scroll/bounds-hidden, or opened before first draw)."""
    return bool(live_specs(plan, ui))


def painted_for(plan, key):
    return next((info for info in reversed(_plan_open_list(plan)) if info["key"] == key), None)


def _retire_picker(plan, ui, info, surviving_painted=()):
    """Retire one picker's option hits and transient UI state by picker identity; keeps painted covers intact."""
    key, opt_action, changed = info["key"], info.get("option_action"), False
    if plan is not None and getattr(plan, "hits", None):
        if getattr(plan, "selects", None) or any(getattr(h, "select_key", None) is not None for h in plan.hits):
            kept = [h for h in plan.hits if getattr(h, "select_key", None) != key]
        elif opt_action is not None:
            kept = [h for h in plan.hits if h[1] != opt_action]
        else:
            kept = plan.hits
        if len(kept) != len(plan.hits):
            plan.hits, changed = kept, True
    if ui is None:
        return changed
    if getattr(ui, "list_highlights", None) is not None:
        ui.list_highlights.pop(key, None)
    if getattr(ui, "lists_followed", None) is not None:
        ui.lists_followed.pop(key, None)
    if getattr(ui, "list_keys", None) is not None:
        ui.list_keys.pop(key, None)
    if getattr(ui, "pressed_select", None) == key:
        ui.pressed = None
        ui.pressed_select = None
    shared = opt_action is not None and any(s.get("option_action") == opt_action for s in surviving_painted)
    if opt_action is not None and not shared:
        if getattr(ui, "hover", None) is not None and ui.hover[0] == opt_action:
            ui.hover = None
            if hasattr(ui, "hover_hit"):
                ui.hover_hit = None
        if getattr(ui, "pressed", None) is not None and ui.pressed[0] == opt_action:
            ui.pressed = None
            if hasattr(ui, "pressed_select"):
                ui.pressed_select = None
    return changed


def _is_picker_action(all_specs, action, value):
    if action is None:
        return False
    for spec in all_specs.values():
        if action == spec.get("option_action") or (spec.get("close_action") is not None and action == spec["close_action"]):
            return True
        if action == spec.get("open_action") and (spec.get("open_value") is None or value == spec.get("open_value")):
            return True
    return False


def _close_spec(spec, close):
    """Invoke a picker's registered close callback (fallback: ``open_action``) at action time."""
    if close is None:
        return
    if spec.get("close_action") is not None:
        close(spec["close_action"], spec.get("close_value"))
    elif spec.get("open_action") is not None:
        close(spec["open_action"], spec.get("open_value"))


def invalidate_popover(plan, ui, swallow=None, action=None, value=None, key=None, close=None):
    """Sync live picker dismissal ownership and retire stale picker input by picker identity.

    When a picker's ``available`` predicate becomes False after an action, or when a different picker opener activates,
    invokes the previous picker's registered close callback via ``close`` (when supplied) and immediately retires its
    hits and dismissal ownership. Keeps painted ``plan.covers`` blocking underlying controls independently until redraw.
    Returns True when cached picker input on ``plan`` (or live picker state) was actually invalidated so hosts dirty
    ``plan_key`` only then."""
    painted, hidden = _plan_open_list(plan), _plan_hidden_list(plan)
    live_map = dict(getattr(ui, "live_selects", None) or {}) if ui is not None else {}
    if not live_map:
        live_map = {info["key"]: info for info in hidden + painted}
        for spec in _plan_extra_open(plan, live_map):
            live_map[spec["key"]] = spec
    if action is None or key is not None:
        target = key if key is not None else (next(reversed(live_map)) if live_map else None)
        if target is None:
            if ui is not None:
                ui.list_hover_muted = None
                if swallow is not None:
                    ui.popover_swallow = swallow
            return bool(getattr(plan, "_select_dirty", False))
        removed = live_map.pop(target, None) or next((s for s in painted + hidden if s["key"] == target), None)
        new_painted = [s for s in painted if s["key"] != target]
        new_hidden = [s for s in hidden if s["key"] != target]
        plan_changed = len(new_painted) != len(painted) or len(new_hidden) != len(hidden)
        _set_plan_selects(plan, new_painted, new_hidden)
        if removed is not None and _retire_picker(plan, ui, removed, new_painted):
            plan_changed = True
        if ui is not None:
            ui.live_selects = live_map or None
            if not new_painted:
                ui.list_hover_muted = None
            if swallow is not None:
                ui.popover_swallow = swallow
        if plan_changed and plan is not None:
            plan._select_dirty = True
        return plan_changed or bool(getattr(plan, "_select_dirty", False))
    all_specs = dict(getattr(plan, "selects", None) or {})
    for spec in list(live_map.values()) + hidden + painted:
        all_specs.setdefault(spec["key"], spec)
    if not all_specs:
        return bool(getattr(plan, "_select_dirty", False))
    picker_act, now_open = _is_picker_action(all_specs, action, value), {}
    opened_keys = {k for k, spec in all_specs.items()
                   if action == spec.get("open_action") and value == spec.get("open_value")}
    switched = any(
        _spec_available(all_specs[k]) is not False
        and ((s_open if (s_open := _spec_open(all_specs[k])) is not None else (k not in live_map)))
        for k in opened_keys)
    for k, spec in all_specs.items():
        if _spec_available(spec) is False:
            if (k in live_map or _spec_open(spec)) and close is not None and spec.get("close_action") is not None:
                close(spec["close_action"], spec.get("close_value"))
            state = False
        elif switched and k not in opened_keys:
            was_open = _spec_open(spec)
            if was_open is True or (was_open is None and k in live_map):
                _close_spec(spec, close)
            state = False
        else:
            state = _spec_open(spec)
        if state is None:
            if action == spec.get("open_action") and value == spec.get("open_value"):
                state = k not in live_map
            elif action == spec.get("option_action") or (spec.get("close_action") is not None
                    and action == spec["close_action"] and (value is None or value == spec.get("close_value"))):
                state = False
            elif k in live_map:
                state = (not picker_act) and spec.get("close_action") is not None
            else:
                state = False
        if state:
            now_open[k] = spec
    new_live = {k: live_map[k] for k in live_map if k in now_open}
    for k, spec in now_open.items():
        new_live.setdefault(k, spec)
    new_painted, new_hidden, retired = [], [], []
    for info in painted:
        if info["key"] not in now_open:
            retired.append(info)
        elif not picker_act:
            retired.append(info)
            new_hidden.append(info)
        else:
            new_painted.append(info)
    for info in hidden:
        if info["key"] in now_open:
            if all(h["key"] != info["key"] for h in new_hidden):
                new_hidden.append(info)
        else:
            retired.append(info)
    for k, info in live_map.items():
        if k not in now_open and all(r["key"] != k for r in retired):
            retired.append(info)
    plan_changed = ([s["key"] for s in new_painted] != [s["key"] for s in painted]
                    or [s["key"] for s in new_hidden] != [s["key"] for s in hidden])
    _set_plan_selects(plan, new_painted, new_hidden)
    for info in retired:
        if _retire_picker(plan, ui, info, new_painted):
            plan_changed = True
    live_changed = list(new_live) != list(live_map)
    if ui is not None:
        ui.live_selects = new_live or None
        if not new_painted:
            ui.list_hover_muted = None
        if swallow is not None:
            ui.popover_swallow = swallow
    if plan_changed and plan is not None:
        plan._select_dirty = True
    return plan_changed or live_changed or bool(getattr(plan, "_select_dirty", False))


def dismiss_popover(plan, ui, act, swallow=None):
    """Invalidate the topmost live picker and invoke its idempotent close callback (fallback: ``open_action``)."""
    live = live_specs(plan, ui)
    if not live:
        invalidate_popover(plan, ui, swallow=swallow)
        return False
    info = live[-1]
    invalidate_popover(plan, ui, swallow=swallow, key=info["key"])
    if info.get("close_action") is not None:
        act(info["close_action"], info.get("close_value"))
    elif info.get("open_action") is not None:
        act(info["open_action"], info.get("open_value"))
    return True


def _clamp_first(first, count, shown):
    return max(0, min(int(first or 0), max(0, count - shown)))


def _painted_range(info):
    """``(lo, hi)`` indices painted in this plan's frame (distinct from pending pre-redraw ``ui.scroll``)."""
    total, shown = len(info["options"]), info["shown"]
    if shown >= total:
        return 0, total
    first = _clamp_first(info.get("first", 0), total, shown)
    return first, first + shown


def _scroll_range(info, ui):
    """``(lo, hi)`` indices in the live scroll viewport (including pending pre-redraw wheel/focus scroll)."""
    total, shown = len(info["options"]), info["shown"]
    if shown >= total:
        return 0, total
    row_h = info.get("row_h") or 1.0
    scroll = (getattr(ui, "scroll", None) or {}).get(info["key"]) if ui is not None else None
    first = int(round(scroll / row_h)) if scroll is not None else info.get("first", 0)
    first = _clamp_first(first, total, shown)
    return first, first + shown


def _option_index(options, target):
    for index, option in enumerate(options):
        if option[0] == target:
            return index
    return -1


def _find_index(options, highlighted, selected):
    """Index of ``highlighted`` in ``options``, falling back to ``selected``, in at most one traversal."""
    if highlighted is None and selected is None:
        return _option_index(options, None)
    if highlighted is None:
        return _option_index(options, selected)
    if selected is None or selected == highlighted:
        return _option_index(options, highlighted)
    fallback = -1
    for index, option in enumerate(options):
        val = option[0]
        if val == highlighted:
            return index
        if fallback < 0 and val == selected:
            fallback = index
    return fallback


def _row_unobscured(info, row_idx):
    """Whether painted row ``row_idx`` lies whole inside ``bounds`` and clear of covers painted above it."""
    rows = info.get("rows")
    if rows is None:
        return True
    if not (0 <= row_idx < len(rows)):
        return False
    rx, ry, rw, rh = rows[row_idx]
    bounds = info.get("bounds")
    if bounds is not None and not (rh > 0.5 and ry >= bounds[0] - 0.5 and ry + rh <= bounds[1] + 0.5):
        return False
    for cx, cy, cw, ch in info.get("above_covers") or ():
        if cw > 0 and ch > 0 and rx < cx + cw - 0.5 and rx + rw > cx + 0.5 and ry < cy + ch - 0.5 and ry + rh > cy + 0.5:
            return False
    return True
