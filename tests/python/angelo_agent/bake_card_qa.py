# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Bake Maps GUI suites' shared checks, split from ``test_blender_bake_maps_job`` (500-line rule).

``keeps_clear``: the card keeps clear of what it bakes (doc/angelo/ui_kit.rst, "Cards that act on objects"; 2.2.0
UI/UX audit CK-1), read from the card as it was last drawn (``card.screen``, ``card_keep_clear.view_screen``). In the
corner: open and hiding at most ``COVER_LIMIT`` of the objects, or folded (no corner was clear) and its title bar
hiding at most that; judged against every corner it had (``card_corner_qa``, which this module starts watching
as it loads, before any card opens). Composing (modal): hiding no more of them than the centred place would.
``time_runner``: each texture-set runner step's longest main-thread call. ``watch_draws`` / ``whole_controls``: the
controls each card draw really drew, each judged whole against the clip it was drawn under; ``offered``, ``texts``,
``scrolled``, ``unseen``: read from the card and its plan (split from ``test_blender_bake_card_states``). Runs inside
Blender (GUI suites)."""

import time

import card_corner_qa

card_corner_qa.watch()   # Every corner layout from here on, so the card's opening is judged too.

CONTROLS = {"button", "checkbox", "disclosure", "kit", "closebtn"}   # card_draw ops that draw a control.
FRAMES = {}   # id(plan) -> (plan, [(control rect, clip or None)]): what the last draw of that plan really drew.


def watch_draws():
    """Record every card draw (idempotent): each control op ``card_draw`` draws, its layout rect and the clip in force
    as it draws, read back from the scissor the draw set (``canvas_rtl.scissor`` maps both ways), or None with the
    scissor test off. ``whole_controls`` judges a plan from its last draw, never from its hit list alone (the review of
    bcf643173f3, MUST 4: hits are cut to the section's window and a renderer could clip the controls away)."""
    import gpu
    from angelo_agent import canvas_rtl, card_draw
    if getattr(card_draw.draw, "_bake_qa", False):
        return
    draw, op_fn, scissor_set, test_set = card_draw.draw, card_draw._op, gpu.state.scissor_set, \
        gpu.state.scissor_test_set
    live = {"frame": None, "test": False, "scissor": None}

    def in_force():
        """The clip in force as a control submits, in layout coordinates, or None: read from the GPU where the build
        reports the test (a card's host inherits Blender's scissor without writing it, scissor_rect.host), else
        from the setters seen; a scissor over the whole view clips nothing."""
        test_get = getattr(gpu.state, "scissor_test_get", None)
        on, rect = (test_get(), tuple(gpu.state.scissor_get())) if test_get else (live["test"], live["scissor"])
        if not on or not rect or tuple(rect) == tuple(gpu.state.viewport_get()):
            return None
        return canvas_rtl.scissor(*rect)

    def drawing(view, plan):
        live["frame"] = []
        try:
            return draw(view, plan)
        finally:
            FRAMES[id(plan)] = (plan, live["frame"])
            live["frame"] = None

    def op(view, ops, index, item, clips, hits=()):
        rect = (item[2] if item[0] == "kit" else item[1]) if item[0] in CONTROLS else None
        if live["frame"] is None or not (isinstance(rect, (tuple, list)) and len(rect) == 4):
            return op_fn(view, ops, index, item, clips, hits)
        painted = Painted(view, tuple(rect), in_force)   # As each submits.
        try:
            return op_fn(painted, ops, index, item, clips, hits)
        finally:
            if painted.boxes:
                live["frame"].append((tuple(rect), in_force(), tuple(painted.boxes), labels(item)))

    def scissor(*rect):
        live["scissor"] = rect
        return scissor_set(*rect)

    def test(on):
        live["test"] = bool(on)
        return test_set(on)
    drawing._bake_qa = True
    card_draw.draw, card_draw._op, gpu.state.scissor_set, gpu.state.scissor_test_set = drawing, op, scissor, test


class Painted:
    """The view a control's renderer draws through, keeping the box of each shape, stroke and text it paints that
    shares area with the control's rect: an op dispatched but skipped by its renderer paints none (the review of
    aa21d6542bd), and each segment of a segmented control needs paint of its own (``whole_controls``)."""

    def __init__(self, view, rect, clip=lambda: None):
        import gpu
        self._view, self._rect, self._clip, self.boxes = view, rect, clip, []
        # The op's own space: a primitive drawn under a further transform (an upright label inside the card's
        # right-to-left mirror, canvas_rtl.upright) is mapped back into it (the Arabic tool-header false failure of
        # recheck 4: segment labels landed outside their segments).
        self._outer = gpu.matrix.get_model_view_matrix().inverted_safe()

    def _layout(self, box):
        import gpu
        from mathutils import Vector
        m = self._outer @ gpu.matrix.get_model_view_matrix()
        if all(abs(m[i][j] - (1.0 if i == j else 0.0)) < 1e-6 for i in range(4) for j in range(4)):
            return box
        x, y, w, h = box
        points = [m @ Vector((px, py, 0.0, 1.0)) for px in (x, x + w) for py in (y, y + h)]
        xs, ys = [q[0] for q in points], [q[1] for q in points]
        return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    def __getattr__(self, name):
        value = getattr(self._view, name)
        if name not in {"shape", "stroke", "text"} or not callable(value):
            return value

        def counted(*args, **kwargs):
            x, y, w, h = self._rect
            if name == "shape":
                box = args[:4]
            elif name == "stroke":
                x1, y1, x2, y2 = args[:4]
                box = (min(x1, x2), min(y1, y2), abs(x2 - x1) + 1, abs(y2 - y1) + 1)
            else:   # Its inked extent, measured as it draws; blank text inks nothing and paints no box.
                box = text_box(self._view, args)
                if box is None:
                    return value(*args, **kwargs)
            box = self._layout(tuple(box)) if len(box) == 4 else box
            if len(box) == 4 and box[0] < x + w and box[0] + box[2] > x and box[1] < y + h and box[1] + box[3] > y:
                # (x, y, w, h, kind, scissor as submitted, the string a label drew)
                self.boxes.append((*box, name, self._clip(), args[0] if name == "text" else None))
            return value(*args, **kwargs)
        return counted


def text_box(view, args):
    """The box a ``view.text(value, x, y, size, ...)`` call inks, (x, y, w, h) from its baseline (a descent of a
    quarter of its size, a cap height of three quarters), its width measured as the view draws it; None for blank
    text, which draws no glyph (review 7 of 556aedb8eaa: an empty segment label once counted as a 1 x 1 box)."""
    from angelo_agent import ui_kit
    value, x, y = args[0], args[1], args[2]
    size = args[3] if len(args) > 3 else 14
    if not isinstance(value, str) or not value.strip():
        return None
    width = ui_kit.measure(view, value, size)
    return (x, y - 0.25 * size, width, size) if width > 0 else None


def labels(item):
    """A segmented control op's own words for each part: ``{value: label}`` from its ``segments`` (None otherwise)."""
    params = item[3] if item[0] == "kit" and len(item) > 3 and isinstance(item[3], dict) else {}
    segments = params.get("segments") or ()
    found = {}
    for spec in segments:
        if isinstance(spec, (tuple, list)) and len(spec) >= 2:
            found[spec[0]] = str(spec[1])
    return found or None


# The words each part of the card's segmented controls must show, pinned here, apart from the card's own
# definitions (review 9 of 8c77be0322c: labels swapped in the definitions passed when read back from them), each as
# the card draws it: PINNED are English source strings the card translates (iface_), so translated at check time;
# NAMES are proper names drawn as they are in every language, never looked up in a catalogue (review 10 of
# 21b0c4ee01b: Blender's Tamil catalogue has entries for "PNG" and "OpenEXR", so translating them at check time failed
# the correctly drawn names); BUILT are formats the card builds from a value.
PINNED = {"mode": {"each": "Each object", "high": "High to low"}}
NAMES = {"format": {"PNG": "PNG", "OPEN_EXR": "OpenEXR"}}
BUILT = {"size": lambda value: "%dK" % (int(value) // 1024), "margin": lambda value: "%s px" % value}


def expected_label(action, value, named):
    """The words a part must show: the pinned ones for ``action``'s ``value``, else the card's own (``named``)."""
    if value in NAMES.get(action, {}):
        return NAMES[action][value]
    if value in PINNED.get(action, {}):
        from angelo_agent.ui_text import iface_
        return iface_(PINNED[action][value])
    if action in BUILT:
        return BUILT[action](value)
    return named.get(value)


def says(text, value, named, action=None):
    """Whether a part's drawn ``text`` is its own label (``expected_label``): exactly, or cut with "…" for a narrow
    control from that very label (the drawn part, isolates and the mark taken off, inside the label, in reading or
    drawn order) and from no other part's (review 9: "Ea…" for "high" passed; review 8: one label drawn for both)."""
    text = str(text or "")
    own = expected_label(action, value, named)
    if own is None:
        return False
    if text == own:
        return True
    if "…" not in text:
        return False
    from angelo_agent import canvas_rtl, rtl_text
    part = rtl_text.strip_isolates(text).replace("…", "").strip()

    def within(label):
        return bool(part) and (part in label or part in canvas_rtl.visual(label, remember=False))
    others = [expected_label(action, key, named) for key in named if key != value]
    return within(own) and not any(label and label != own and within(label) for label in others)


def drawn(plan):
    """The controls the last draw of ``plan`` drew, or None before it is drawn."""
    frame = FRAMES.get(id(plan))
    return frame[1] if frame is not None and frame[0] is plan else None


def whole_controls(plan, region_w, region_h, slack=1.0):
    """``(action, value)`` of each control the last draw of ``plan`` drew wholly in view: its full bounds (the hit and
    every control op it shares area with and that painted something within the hit's own width, inside the scissor in
    force as it was submitted (a label: its whole inked box, ``text_box``; a shape or stroke: some of its area), with
    the hit's own label when the control labels its parts: a hit cut to a
    scrolling window keeps the op's full height; a segment its op's height) inside the view and inside the clip each
    of those ops was drawn under, touching an edge allowed. A hit no drawn control shares area with is not in view.
    ``slack`` is a whole pixel: a scissor truncates its rect to whole pixels (``canvas_rtl.scissor``), so a flush edge
    at n + 0.7 is clipped at n."""
    ops = drawn(plan) or []

    def area(a, b):
        w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
        h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
        return w * h if w > 0 and h > 0 else 0.0

    def within(r, box):
        return box[0] - slack <= r[0] and r[0] + r[2] <= box[0] + box[2] + slack and box[1] - slack <= r[1] \
            and r[1] + r[3] <= box[1] + box[3] + slack
    found = set()
    for hit, action, value in plan.hits:
        def own(box, named=None):   # Painted within this hit's width (a label: where it starts), inside its scissor
            # as submitted; a label that names its parts, this part's own words (``named``: value -> label).
            if not hit[0] - slack <= box[0] or box[0] + (box[2] if box[4] != "text" else 0) > hit[0] + hit[2] + slack:
                return False
            if box[4] == "text" and named and value in named and not says(box[6], value, named, action):
                return False
            if box[5] is None:
                return True
            return within(box[:4], box[5]) if box[4] == "text" else area(box[:4], box[5]) > 0
        touching = []
        for rect, clip, boxes, named in ops:
            if area(rect, hit) <= 0 or not any(own(box, named) for box in boxes):
                continue   # Nothing painted within this hit's own width: a shared track alone is not a segment.
            if any(box[4] == "text" for box in boxes) and not any(own(box, named) and box[4] == "text"
                                                                  for box in boxes):
                continue   # A control that labels its parts: this part's own label is gone (or clipped away).
            touching.append((rect, clip))
        if not touching:
            continue
        top = max([hit[1] + hit[3]] + [rect[1] + rect[3] for rect, _clip in touching])
        bottom = min([hit[1]] + [rect[1] for rect, _clip in touching])
        full = (hit[0], bottom, hit[2], top - bottom)
        if within(full, (0, 0, region_w, region_h)) and all(clip is None or within(full, clip)
                                                             for _rect, clip in touching):
            found.add((action, value))
    return found


def explain(plan, region_w, region_h, missing):
    """Why each ``(action, value)`` in ``missing`` was not judged wholly in view by ``whole_controls``, from the same
    last draw: its hits, and every drawn control op sharing area with one, with the op's clip and the first boxes it
    painted (layout pixels). A diagnostic for the receipt (recheck 5: Arabic with the tool header)."""
    ops, found = drawn(plan) or [], {}
    for hit, action, value in plan.hits:
        if [action, value] not in [list(item) for item in missing]:
            continue
        rows = found.setdefault("%s:%s" % (action, value), [])
        near = [{"rect": [round(v, 1) for v in rect], "clip": clip and [round(v, 1) for v in clip],
                 "boxes": [[round(v, 1) if isinstance(v, float) else v for v in box[:5]] for box in boxes[:6]]}
                for rect, clip, boxes, _named in ops if min(rect[0] + rect[2], hit[0] + hit[2]) > max(rect[0], hit[0])
                and min(rect[1] + rect[3], hit[1] + hit[3]) > max(rect[1], hit[1])]
        rows.append({"hit": [round(v, 1) for v in hit], "region": [region_w, region_h], "ops": near})
    return found


def keeps_clear(measured, name):
    """Whether the active Bake Maps card keeps clear of what it bakes, its shares in ``measured[name]``."""
    import bpy
    from angelo_agent import card_host, card_keep_clear as keep, card_kit as kit
    active = card_host._active
    card, plan = active.card, active.plan
    area = next(a for w in bpy.context.window_manager.windows for a in w.screen.areas
                if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    target = (keep.targets_of(card.screen[1]) or [None])[0]
    drawn = plan.card   # Where it is on screen in both directions (a card mirrors about its own rectangle).
    found = measured[name] = {"target": target, "card": [round(v, 1) for v in drawn], "phase": card.phase,
                              "folded": bool(card.fold.folded), "region": [region.width, region.height]}
    if target is None:   # Nothing it bakes shows in the view: nothing to hide.
        return card.screen is not keep.NOTHING
    found["hidden"] = round(keep.covered(drawn, target), 4)
    if not card.modal:
        # In its corner, open or folded: every corner layout it made since it opened kept the rule, its fold decided
        # by what it would hide open as it opened, and what it draws is one of them (card_corner_qa; the reviews of
        # a8e4be4adc2 and f4a849770ff, MUST 8). Folded, its title bar alone also hides at most COVER_LIMIT.
        import card_corner_qa
        judged = found["corner"] = card_corner_qa.judgement(card.fold, drawn)
        return judged["ok"] and (not card.fold.folded or found["hidden"] <= keep.COVER_LIMIT + 1e-6)
    kept = card.screen
    card.screen = (kept[0], None, kept[2])   # Laid out as it would be without the objects: centred.
    try:
        centred = card.layout(card_host._view, region.width, region.height, bpy.context.preferences.system.ui_scale,
                              kit.UiState())
    finally:
        card.screen = kept
    found["centred_hidden"] = round(keep.covered(centred.card, target), 4)
    return found["hidden"] <= found["centred_hidden"] + 1e-6


def time_runner(times):
    """Wrap the texture-set runner's main-thread steps to record each one's longest call in ``times``
    (``runner_main_thread_s``)."""
    from angelo_agent import job_bake_maps
    cls = job_bake_maps.TextureSetRunner
    for name in ("admit", "_start", "_next", "_complete_step", "_check_step", "_poll_bakes", "_publish_set",
                 "_materials", "_finish"):
        original = getattr(cls, name)

        def timed(self, *args, _original=original, _name=name, **kwargs):
            began = time.perf_counter()
            try:
                return _original(self, *args, **kwargs)
            finally:
                spent = time.perf_counter() - began
                times[_name] = round(max(times.get(_name, 0.0), spent), 4)
        setattr(cls, name, timed)


def texts(plan):
    """Every string the card draws: text and mono ops, and a kit control's own words (a notice's title, a toggle's
    label and caption, a checkbox's label), which it keeps in its parameters."""
    found = []
    for op in plan.ops:
        for part in op[1:]:
            if isinstance(part, str) and part.strip():
                found.append(part)
            elif isinstance(part, dict):
                found += [part[key] for key in ("title", "body", "label", "caption")
                          if isinstance(part.get(key), str) and part[key].strip()]
    return found


def offered(card):
    """Each control the Bake Maps card offers, read from the card's own state and its value lists, never its layout:
    the bake mode (several objects with an active one or pairs), the shared atlas (several aimed objects), every
    material map unless Automatic, every mesh map, every size, format and margin segment, the PNG depth switch, the
    material switch, packing, the packed map's disclosure and, open, its name and four channels, and Bake.
    ``(action, value)``; None: any value."""
    # The size and margin choices come from the module that draws them (bake_maps_card_output), never a copy.
    from angelo_agent import bake_maps_card_output as output, bake_maps_spec as spec
    wanted = []
    if len(card.objects) > 1 and (card.active or card.pairs):
        wanted += [("mode", "each"), ("mode", "high")]
    if len(card.aimed()) > 1:
        wanted += [("atlas", None)]
    wanted += [("map", channel) for channel in (() if card.auto else spec.MATERIAL_CHANNELS)]
    wanted += [("mesh", channel) for channel in spec.MESH_CHANNELS]
    wanted += [("auto", None), ("material", None), ("packing_open", None), ("bake", None)]
    wanted += [("size", str(size)) for size in output.SIZES] + [("format", "PNG"), ("format", "OPEN_EXR")]
    wanted += [("margin", str(margin)) for margin in output.MARGINS]
    wanted += [("deep", None)] if card.image_format == "PNG" else []
    wanted += [("pack_toggle", None)]
    wanted += [("pack_name", None)] + [("pack_open", str(i)) for i in range(4)] if card.pack.expanded else []
    return wanted


def unseen(wanted, seen):
    return [[a, v] for a, v in wanted if not any(a == sa and (v is None or v == sv) for sa, sv in seen)]


def scrolled(plan):
    """Each of the card's scroll sections: its offset and how far it can go ({} when the card fits whole)."""
    return {str(key): [round(box["offset"], 1), round(box["content"] - box["visible"], 1)]
            for key, box in plan.scroll.items()}


def relayout(step, plan, whole, natural, room, low=0.3, high=4.0, up=1.3, down=0.8):
    """The next move toward a card laid out whole right after it scrolled, in any window: ``step`` (``factor``: times
    the starting Resolution Scale, ``up``: still raising it, ``path``, ``whole_seen``: an earlier draw fitted whole)
    and the plan drawn at it (``natural``: its unlimited height, ``room``: what the view leaves it). Raised until the
    card scrolls (any section; the last request clamped to ``high``), then lowered until it fits ``whole``: "whole"
    there, "next" to lay it out at ``step["factor"]``, "failed" when it never scrolls at ``high`` or never fits again
    where it could, "unreachable" only with the geometry for it: Blender's Resolution Scale at its floor (unchanged by
    the last step down), its natural height above the room, and no earlier draw of it whole in this window."""
    import bpy
    scale = round(bpy.context.preferences.view.ui_scale, 3)
    step["path"].append([round(step["factor"], 3), scale, sorted(map(str, plan.scroll)), round(natural, 1),
                         round(room, 1)])
    if not plan.scroll:
        step["whole_seen"] = step.get("whole_seen") or not step["up"]
    if step["up"] and plan.scroll:
        step["up"] = False
    elif not step["up"] and whole:
        return "whole"
    if step["up"]:
        if step["factor"] >= high:
            return "failed"
        step["factor"] = min(high, step["factor"] * up)
        return "next"
    floor = len(step["path"]) > 1 and step["path"][-2][1] == scale
    if floor or step["factor"] * down < low:
        return "unreachable" if floor and natural > room + 0.5 and not step.get("whole_seen") else "failed"
    step["factor"] *= down
    return "next"


def room_of(plan):
    """The height ``card_kit.Builder.place`` let ``plan``'s card take: from its top down to the floor the kit keeps
    (a cover's inset plus its gap, else the view's edge margin), as ``card_kit_fit.relimit`` limits it."""
    from angelo_agent import card_kit_fit, card_room
    s = plan.scale
    floor = plan.inset + card_room.GAP * s if plan.inset else card_kit_fit.EDGE * s
    return plan.card[1] + plan.card[3] - floor


REQUIRED = {"bake": 1, "close": 2, "light_toggle": 1}   # Footer Bake; footer Cancel and the title-bar x; Lighting.


def unclipped_hits(plan, region_w, region_h):
    """Each hit of ``plan``'s last draw that no control op drew on, or that a control op drew on under a scissor or
    outside the view (a whole card clips nothing): ``[[rect, action, value, why]]``. Every hit is judged on its own,
    so a footer Cancel and a title-bar x that share ``close`` are each checked (2.2.0 F5b: the stale section scissor
    cut the footer away while the header stayed)."""
    ops, bad = drawn(plan) or [], []
    for hit, action, value in plan.hits:
        mine = [(clip, boxes) for rect, clip, boxes, _named in ops
                if min(rect[0] + rect[2], hit[0] + hit[2]) > max(rect[0], hit[0])
                and min(rect[1] + rect[3], hit[1] + hit[3]) > max(rect[1], hit[1]) and boxes]
        cut = any(clip is not None and not all(clip[0] - 1 <= box[0] and box[0] + box[2] <= clip[0] + clip[2] + 1
                                               and clip[1] - 1 <= box[1] and box[1] + box[3] <= clip[1] + clip[3] + 1
                                               for box in boxes) for clip, boxes in mine)   # Paint the clip cuts.
        why = "not drawn" if not mine else "clipped" if cut else \
            "outside the view" if not (0 <= hit[0] and hit[0] + hit[2] <= region_w + 1 and 0 <= hit[1]
                                       and hit[1] + hit[3] <= region_h + 1) else None
        if why:
            bad.append([[round(v, 1) for v in hit], action, value, why])
    for action, count in REQUIRED.items():   # A control whose op and hit both went is no hit to judge: count them.
        if sum(1 for _h, act, _v in plan.hits if act == action) < count:
            bad.append([None, action, None, "fewer than %d drawn" % count])
    return bad
