# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a card that acts on objects stood, judged by the rule (doc/angelo/ui_kit.rst, "Cards that act on objects";
card_keep_clear, card_fold), for GUI suites: ``watch`` records every corner placement ``card_fold.layout`` makes, and
each is judged as it happens against the four corners it had (the review of f4a849770ff, MUST 8):

- Every corner it was offered is a corner of the view (``legal``: measured here from the side strips, the headers and
  the shelf, never the centre), and the card stands in one of them (its left edge and top where that corner puts it).
- That corner covers the least of the overlays of any corner, then the least of its objects: exactly, unless it is
  the very corner it had, where ``card_keep_clear.best_corner``'s documented tolerance (a quarter of the card, or of
  the objects when they are smaller) applies; a switch to another corner gets no tolerance (review of bcf643173f3).
- On the layout where it opens (its fold not yet decided), it folds exactly when open, in that corner, it would hide
  more than ``card_fold.FOLD_SHARE`` of its objects.
- Open, it peeks exactly when it hides more than ``card_keep_clear.COVER_LIMIT``; folded, it never peeks.

The corner positions come from ``card_keep_clear.score_corners`` (the four corners); the areas and every ranking are
measured here from the rectangles. ``judge`` and ``judge_layout`` are pure; ``watch`` runs inside Blender."""

EPSILON = 0.5    # Pixels, and square pixels, of rounding a placement may differ by.
RECORD = {}      # id(fold) -> {"fold", "opening", "layouts", "first_failure", "recent"}
RECENT = 40      # Layouts kept per card to find the one it draws.


def overlap(a, b):
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def share(card, main):
    """The share of ``main`` (x, y, w, h) that ``card`` hides; 0 without one."""
    if not main or main[2] <= 0 or main[3] <= 0:
        return 0.0
    return overlap(card, main) / (main[2] * main[3])


def corners(positions, width, height, overlays, targets):
    """Each corner ``(x, top)`` as ``{"rect", "overlays", "objects"}``: the square pixels of the overlays and of the
    objects a ``width`` x ``height`` card there would hide."""
    found = []
    for x, top in positions:
        rect = (x, top - height, width, height)
        found.append({"rect": rect, "overlays": sum(overlap(rect, o) for o in overlays),
                      "objects": sum(overlap(rect, t) for t in targets)})
    return found


def anchors(width, height, scale, region_w, region_h, sides, top_edge, shelf, overlays):
    """The card's four corners as ``(x, top)``, measured here from the view (the reviews of bcf643173f3 and
    aa21d6542bd: never from the product's own list): 20 px (times the scale) inside the side strips and the headers
    (``sides``: left and right pixels covered), a bottom corner above the shelf and above every overlay in the view's
    lower half in its column (8 px clear), a top corner under the headers, each held down to keep 10 px of the view
    above its title."""
    margin, (left, right) = 20 * scale, sides
    xs = (max(left + margin, region_w - right - width - margin), left + margin)
    found = []
    for x in xs:
        bottom = shelf + margin
        for px, py, pw, ph in overlays:
            if px < x + width and px + pw > x and py < region_h / 2:
                bottom = max(bottom, py + ph + 8 * scale)
        found.append((x, bottom + height))
    found += [(x, region_h - top_edge - margin) for x in xs]
    return [(x, min(top, region_h - 10 * scale)) for x, top in found]


def legal(rect, places):
    """Whether ``rect`` (x, y, w, h) stands at one of the measured corners ``places`` (``anchors``)."""
    return any(abs(rect[0] - x) <= EPSILON and abs(rect[1] + rect[3] - top) <= EPSILON for x, top in places)


def judge(call):
    """Why one placement broke the corner rule (empty when it kept it). ``call``: ``corners`` (the product's scored
    places), ``card`` (the placed rect), ``size`` (the card's scored width and height), ``previous`` (the corner it
    had, or None), ``target_area`` and, when measured, ``anchors`` (``anchors``: the four corners measured here) with
    ``placed`` (each anchor after the kit's final placement, ``card_room.place``: a short view holds its top down).
    The product's places must be the measured corners one to one; the ranking is made on the measured corners'
    own areas (``measured``), never on the product's list (the review of 3ebfb6d2fba)."""
    width, height = call["size"]
    card = call["card"]
    places, options = call.get("anchors"), call["corners"]
    if places is not None:
        offered = sorted((round(c["rect"][0], 1), round(c["rect"][1] + height, 1)) for c in options)
        if len(offered) != len(places) or any(abs(a[0] - b[0]) > EPSILON or abs(a[1] - b[1]) > EPSILON
                                              for a, b in zip(offered, sorted(places))):
            return [f"its corner list {offered} is not the view's corners {sorted(places)}"]
        options = call.get("measured", options)
    stands = call.get("placed") or [(c["rect"][0], c["rect"][1] + height) for c in options]
    at = [i for i, (x, top) in enumerate(stands)
          if abs(x - card[0]) <= EPSILON and abs(top - (card[1] + card[3])) <= EPSILON]
    if not at:
        return ["it stands in none of its corners (its left edge and top match no corner)"]
    # Corners the kit's final placement brings to the same place (a short view): the card may be any of them.
    least = min(c["overlays"] for c in options)
    best = min(c["objects"] for c in options if c["overlays"] <= least + EPSILON)
    area = call.get("target_area") or width * height
    why = []
    for index in at:
        mine = options[index]
        if mine["overlays"] > least + EPSILON:
            why.append(f"its corner hides {mine['overlays']:.0f} px\u00b2 of the overlays where one hides {least:.0f}")
            continue
        kept = call["previous"] == index   # Only the very corner it keeps has the tolerance.
        slack = 0.25 * min(width * height, area) if kept else 0.0
        if mine["objects"] <= best + slack + EPSILON:
            return []
        why.append(f"its {'kept corner' if kept else 'corner'} hides {mine['objects']:.0f} px\u00b2 of the objects"
                   f" where one hides {best:.0f} (tolerance {slack:.0f})")
    return why[:1]


def judge_layout(layout):
    """Why one ``card_fold.layout`` call broke the rule (empty when it kept it): every placement it made, the fold on
    the layout where the card opened, and the peek of the plan it returned."""
    from angelo_agent import card_fold, card_keep_clear as keep
    why = [reason for call in layout["calls"] for reason in judge(call)]
    if layout["opening"]:
        opened = [call for call in layout["calls"] if call["folded"] is False]
        if not opened:
            why.append("it opened without laying itself out open first")
        else:
            hidden = share(opened[0]["card"], layout["main"])
            if layout["folded"] != (hidden > card_fold.FOLD_SHARE):
                why.append(f"it opened {'folded' if layout['folded'] else 'open'} while open it hides "
                           f"{hidden:.3f} of its objects (fold above {card_fold.FOLD_SHARE})")
    hidden = share(layout["card"], layout["main"])
    should_peek = not layout["folded"] and hidden > keep.COVER_LIMIT
    if layout["peeks"] != should_peek:
        why.append(f"it {'peeks' if layout['peeks'] else 'is solid'} while {'folded' if layout['folded'] else 'open'}"
                   f" and hiding {hidden:.3f} of its objects (peek above {keep.COVER_LIMIT})")
    return why


def watch():
    """Record and judge every corner placement from now on (idempotent). Each card's record is keyed by its
    ``Fold``."""
    from angelo_agent import card_fold, card_keep_clear as keep, card_room
    if getattr(card_fold.layout, "_corner_qa", False):
        return RECORD
    real_layout, real_place = card_fold.layout, keep.place_corner
    current = []

    def layout(fold, build, region_w, region_h, scale, screen, rtl=False, anchored=None):
        if anchored is not None:   # Where the person dragged it: the corner and fold rules step aside.
            return real_layout(fold, build, region_w, region_h, scale, screen, rtl, anchored)
        entry = {"opening": fold.folded is None, "calls": [],
                 "main": (keep.targets_of(screen[1]) or [None])[0]}
        tagged = {}

        def build_tagged(size, folded):
            built = build(size, folded)
            tagged[id(built)] = folded
            return built
        current.append((entry, tagged))
        try:
            plan = real_layout(fold, build_tagged, region_w, region_h, scale, screen, rtl, anchored)
        finally:
            current.pop()
        entry.update(folded=bool(fold.folded), card=tuple(plan.card), peeks=plan.peek is not None)
        try:
            entry["why"] = judge_layout(entry)
        except Exception as error:   # A judge that cannot read the layout fails it, never the drawing.
            entry["why"] = [f"the layout could not be judged: {error!r}"]
        record = RECORD.get(id(fold))
        if record is None or record["fold"] is not fold:
            record = RECORD[id(fold)] = {"fold": fold, "opening": None, "layouts": 0, "first_failure": None,
                                         "recent": []}
        record["layouts"] += 1
        record["recent"] = (record["recent"] + [entry])[-RECENT:]
        if entry["opening"] and record["opening"] is None:
            record["opening"] = entry
        if entry["why"] and record["first_failure"] is None:
            record["first_failure"] = entry
        return plan

    def place(builder, region_w, region_h, keep_clear=(), target=None, rtl=False, previous=None, edges=(0, 0, 0)):
        # The size and the corners as the product scores them, read BEFORE it places the card (placing can shorten
        # the builder: a card taller than its view scrolls; the review of a428a4e5999).
        width, height = builder.width, builder.height()
        positions = [(x, top) for _key, x, top in
                     keep.score_corners(builder, region_w, region_h, keep_clear, target, rtl, edges)]
        result = real_place(builder, region_w, region_h, keep_clear, target, rtl, previous, edges)
        if current:
            entry, tagged = current[-1]
            overlays = list(keep_clear) + [tuple(r) for r in (getattr(builder.ui, "covers", ()) or ())]
            targets = keep.targets_of(target)
            scale, (left, right, top_edge) = builder.s, (edges or (0, 0, 0))
            room_left, room_right = card_room.insets(builder.ui, region_w, scale)
            places = anchors(width, height, scale, region_w, region_h, (max(left, room_left), max(right, room_right)),
                             top_edge, getattr(builder.ui, "bottom_inset", 0.0), overlays)
            placed = [card_room.place(builder.ui, x, top, width, height, scale, (region_w, region_h))[:2]
                      for x, top in places]
            entry["calls"].append({"folded": tagged.get(id(builder)), "previous": previous, "size": (width, height),
                                   "anchors": places, "placed": placed,
                                   "measured": corners(places, width, height, overlays, targets),
                                   "card": tuple(result[0].card), "corners": corners(positions, width, height,
                                                                                      overlays, targets),
                                   "target_area": sum(t[2] * t[3] for t in targets)})
        return result
    layout._corner_qa = True
    card_fold.layout, keep.place_corner = layout, place
    return RECORD


def judgement(fold, drawn=None):
    """``{"ok", "why", ...}`` for the card keeping ``fold``: its opening was seen and kept the fold rule, every layout
    since kept the corner and peek rules, and what it draws (``drawn``, its plan's card) is one of them (the latest
    such layout is reported; without ``drawn``, the latest of all)."""
    record = RECORD.get(id(fold))
    if record is None or record["fold"] is not fold:
        return {"ok": False, "why": ["no corner layout of this card was recorded (watch() runs before it opens)"]}
    why = []
    if record["opening"] is None:
        why.append("its opening layout was not recorded")
    failure = record["first_failure"]
    if failure is not None:
        why += failure["why"]
    last = record["recent"][-1]
    if drawn is not None:
        matching = [entry for entry in record["recent"]
                    if all(abs(a - b) <= EPSILON for a, b in zip(entry["card"], drawn))]
        if matching:
            last = matching[-1]
        else:
            why.append(f"it draws {tuple(round(v, 1) for v in drawn)}, which none of its recent corner layouts "
                       f"placed (latest {tuple(round(v, 1) for v in last['card'])})")
    return {"ok": not why, "why": why, "layouts": record["layouts"],
            "opened_folded": record["opening"]["folded"] if record["opening"] else None,
            "last": {"card": [round(v, 1) for v in last["card"]], "folded": last["folded"], "peeks": last["peeks"],
                     "hidden": round(share(last["card"], last["main"]), 4)}}
