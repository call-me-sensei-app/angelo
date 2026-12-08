# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How a surface's controls become C's consent regions (``grant_guard.canvas_regions``): at most
``grant_guard.MAX_REGIONS`` of them in the surface's order, and each as whole device pixels. Covers (``chat_covers``)
split ordinary controls into strips and drop a grant they touch whole; neither may give a grant anything the frame
without covers did not (its footprint, its place under the cap: 2.2.0 final audit and the reviews of the chat
covers). Pure."""


from .canvas_focus import controls as _controls, hit_origin as _origin

_over_cap = {}   # surface -> the control count last reported over limit (one line per change, not per frame)


def _groups(controls):
    """Group fragments stamped by ``canvas_focus.occlude`` with the same ``origin`` id. Unsplit controls (``origin`` is
    None) — even adjacent ones sharing ``(action, value)`` — always stay separate groups."""
    groups, by_origin = [], {}
    for index, hit in enumerate(controls):
        origin = _origin(hit)
        if origin is not None and origin in by_origin:
            by_origin[origin].append((index, hit))
        else:
            members = [(index, hit)]
            groups.append(((hit[1], hit[2]), members))
            if origin is not None:
                by_origin[origin] = members
    return groups


def _area(hit):
    rect = hit[0]
    return max(0.0, rect[2]) * max(0.0, rect[3])


def capped(surface, hits, shielded, limit):
    """The controls among ``hits`` (``canvas_focus.controls``: a shield, a disabled or info hit is none), at most
    ``limit`` C regions in the surface's own order. When covers split controls into multiple fragments past ``limit``,
    each of the first ``limit`` controls gets its largest fragment first so split fragments never push later controls
    (such as an open popover's options) past the cap, and any spare budget goes to the largest remaining fragments.
    Every original control still takes at least one slot, so a grant past the cap stays out exactly where it did."""
    controls = _controls(hits)
    if len(controls) <= limit:
        _over_cap.pop(surface, None)
        return controls
    groups = _groups(controls)
    if len(groups) > limit and _over_cap.get(surface) != len(groups):
        _over_cap[surface] = len(groups)
        print("Angelo: %s draws %d controls; C takes the first %d" % (surface, len(groups), limit))
    elif len(groups) <= limit:
        _over_cap.pop(surface, None)
    head = groups[:limit]
    chosen, extras = [], []
    for _key, members in head:
        primary = max(members, key=lambda entry: _area(entry[1]))
        chosen.append(primary)
        extras.extend(entry for entry in members if entry[0] != primary[0])
    spare = limit - len(chosen)
    if spare > 0 and extras:
        extras.sort(key=lambda entry: _area(entry[1]), reverse=True)
        chosen.extend(extras[:spare])
    chosen.sort(key=lambda entry: entry[0])   # Original surface order preserved.
    return [hit for _index, hit in chosen]


def base_bounded(hits, removed, shielded, limit):
    """``hits`` without a shielded control (a grant) that the frame without covers might have left past C's cap:
    ``removed`` controls a cover took this frame could all have come before it, so a grant at position ``i`` among the
    controls stays only while ``i + removed < limit``. Never admits a grant the earlier batch did not (Codex r4)."""
    if not removed:
        return hits
    kept, index = [], 0
    for hit in hits:
        if hit[1] in shielded and index + removed >= limit:
            continue
        kept.append(hit)
        if _controls([hit]):
            index += 1
    return kept


def inward(x, y, width, height, exact=False):
    """``(x, y, width, height)`` (device pixels, fractional) as whole pixels for C's half-open region. ``exact`` (a
    grant: an approval, a script allowance): the earlier truncation itself (``int`` of the start and of the size), so a
    grant's native footprint, its aim included, is pixel for pixel what it was before covers (Codex r4). Otherwise the
    whole pixels wholly inside it and inside that truncation: the start rounds up, the end is the lesser of the
    rounded-down end and the truncated one, so a strip a cover left never reaches the cover's pixel at a fractional
    scale and no region gains a pixel."""
    import math
    if exact:   # Even an empty one, as before: C matches a moved copy against it (Codex r10).
        return int(x), int(y), int(width), int(height)
    x0, y0 = math.ceil(x - 1e-6), math.ceil(y - 1e-6)
    x1 = min(math.floor(x + width + 1e-6), int(x) + int(width))
    y1 = min(math.floor(y + height + 1e-6), int(y) + int(height))
    return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None   # None: no whole pixel inside it.
