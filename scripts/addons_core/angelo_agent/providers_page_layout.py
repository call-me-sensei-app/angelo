# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Layout of Preferences > AI Providers: one centred column of sections, drawn on Angelo's canvas.

Pure: takes the page *model* (``providers_page_model.build``: every string already translated) and a
measuring view, and returns a ``card_kit.Plan`` in region pixels (y up) whose ops ``providers_page_draw``
draws and whose hits the input modal tests. No ``bpy``, so it is host-tested with a fake view.

API: ``layout(view, model, region_w, top, scale, ui) -> Plan`` (``top`` is the page's top edge in region
pixels: the View2D scroll moves it); ``plan.card[3]`` is the page height the panel's spacer reserves.
"""

from . import card_kit as kit, connect_settle, ui_tokens as tk
from .card_kit import Plan, _state

MAX_WIDTH = 720
NARROW = 540            # Below this column width the readiness chip moves under the name.
GLYPH_TONES = {"teal": "check", "managed": "lock"}   # A chip of these tones leads with that glyph.
MIN_TEXT = 300          # A row's text column is never narrower: wider controls move below the text instead.
BANNER_ASPECT = 480 / 1520   # welcome_screen.BANNER_ASPECT (the banner art's height over width).
def tones():
    """Current draw's status colours; a plan stores resolved colours, not import-time values."""
    return {"teal": (tk.TEAL, tk.TEAL_SOFT), "amber": (tk.AMBER, tk.AMBER_SOFT),
            "coral": (tk.CORAL, tk.CORAL_SOFT), "muted": (tk.MUTED, tk.NEUTRAL_SOFT),
            "managed": (tk.AMBER, tk.AMBER_SOFT)}   # A setting the organization's policy decides: with the lock glyph.


def __getattr__(name):
    if name == "PAGE_BG": return tk.DETAIL_FILL
    if name == "TONES": return tones()
    raise AttributeError("module %r has no attribute %r" % (__name__, name))



class Page:
    """Top-down cursor over the column. Items are card-relative (x from the column's left, y down)."""

    def __init__(self, view, scale, width, ui):
        self.view, self.s, self.ui, self.width = view, scale, ui, width
        self.y, self.items, self.hits, self.focus = 0.0, [], [], []
        self.anchors = {}   # A section's ``id`` -> its top (page y): where a section is, whatever its language.
        self.tips = {}   # (action, value) -> message id: icon-only buttons' tooltips (card_tips)
        self.tip_places = {}   # (action, value) -> (x, w, h) in the page: which hit is the icon (card_tips._at)

    def measure(self, text, size, mono=False):
        return self.view.measure(text, size * self.s, self.view._mono if mono else self.view._font)
    def lines(self, text, width, size):
        return [line.rstrip("\n") for line, _ in self.view.wrap(text, max(40, int(width)), round(size * self.s, 2), self.view._font)]

    def text_block(self, text, x, top, width, size, color, leading=1.45):
        height = size * self.s * leading
        rows = self.lines(text, width, size) if text else []
        for index, line in enumerate(rows):
            if line: self.items.append(("text", line, x, top + index * height, size * self.s, height, color))
        return len(rows) * height

    def rect(self, x, top, w, h, color, radius=0):
        item = ["rect", x, top, w, h, color, radius * self.s]; self.items.append(item); return item

    def hit(self, x, top, w, h, action, value, enabled=True):
        if enabled: self.hits.append((x, top, w, h, action, value)); self.focus.append((action, value))

    def button(self, x, top, label, style, action, value, enabled=True, size=13, height=30, icon=None):
        s = self.s
        w = self.measure(label, size) + 2 * 15 * s + (18 * s if icon else 0)
        self.items.append(("button", x, top, w, height * s, label, style, action, value, enabled, size * s, icon))
        self.hit(x, top, w, height * s, action, value, enabled)
        return w

    def button_width(self, label, size=13, icon=None):
        return self.measure(label, size) + 2 * 15 * self.s + (18 * self.s if icon else 0)

    def icon_button(self, x, top, glyph, action, value, tip):
        """A round button that is only an icon; ``tip`` (a message id) is its tooltip (``card_tips``)."""
        if not tip:
            raise ValueError("an icon-only button says what it does: give %s a tip" % action)
        side = 30 * self.s
        self.items.append(("iconbtn", x, top, side, glyph, action, value))
        self.hit(x, top, side, side, action, value)
        self.tips[(action, value)] = tip
        self.tip_places[(action, value)] = (x, side, side)
        return side

    def chip(self, x, top, label, tone, size=11.5, spinner=False):
        """A pill; returns its width."""
        s = self.s
        w = self.chip_width(label, tone, size, spinner)   # One width rule: a glyph tone's chip leaves its glyph room.
        self.items.append(("chip", x, top, w, 21 * s, label, tone, size * s, spinner))
        return w

    def chip_width(self, label, tone, size=11.5, spinner=False):
        return self.measure(label, size) + 2 * 9 * self.s + (14 * self.s if tone in GLYPH_TONES or spinner else 0)


def layout(view, model, region_w, top, scale, ui=None):
    ui = ui or kit.UiState()
    s = scale
    width = min(MAX_WIDTH * s, region_w - 2 * 20 * s)
    page = Page(view, s, width, ui)
    page.y = 24 * s
    _hero(page, model["hero"])
    if model.get("nav"):
        _nav(page, model["nav"])
    if model.get("attention"):
        _attention(page, model["attention"])
    if model.get("team"):
        _team(page, model["team"])
    for section in model.get("sections", ()):
        _section(page, section)
    if model.get("trust"):
        page.y += 6 * s
        page.y += page.text_block(model["trust"], 20 * s, page.y, width - 40 * s, 12, tk.MUTED)
    page.y += 32 * s
    return _place(page, (region_w - width) / 2, top, region_w)


# -- sections ------------------------------------------------------------------------------------------------

def _hero(page, hero):
    """The title over Angelo's raven banner (the welcome screen's art, like the About card); a plain card and
    the drawn mark without the art (an undownloaded asset)."""
    s, w = page.s, page.width
    top, pad = page.y, 28 * s
    panel = page.rect(0, top, w, 0, tk.CARD, 16)
    art_h, text_w, y = 0, w - 2 * pad - (90 * s if w > 460 * s else 0), top + pad
    on_banner = bool(hero.get("banner") and w >= 560 * s)
    if hero.get("banner"):
        inset = 3 * s
        art_h = (w - 2 * inset) * BANNER_ASPECT
        page.items.append(("paint", "banner", inset, top + inset, w - 2 * inset, art_h))
        if on_banner:      # The banner's left half is dark and text-free: the title sits there.
            text_w, y = w * 0.5 - pad, top + max(pad, art_h * 0.14)
        else:              # Too narrow to share: the art on top, the text under it.
            y, art_h = top + art_h + 2 * inset + 16 * s, 0
    y += page.text_block(hero["title"], pad, y, text_w, 28, tk.OVERLAY_TEXT if on_banner else tk.TEXT, 1.3) + 6 * s
    y += page.text_block(hero["purpose"], pad, y, text_w, 14, tk.OVERLAY_SUBTITLE if on_banner else tk.SUBTITLE) + 16 * s
    if hero.get("add"):
        page.button(pad, y, hero["add"], hero.get("add_style", "primary"), hero.get("add_action", "add"), "", height=36, size=13.5,
                    icon=None if hero.get("add_action") else "plus")
        y += 36 * s
    y = max(y + pad, top + art_h + 6 * s)
    if not hero.get("banner") and w > 460 * s:
        page.items.append(("mark", w - pad - 72 * s, top + pad, 72 * s))
    panel[4] = y - top
    page.items.insert(page.items.index(panel), ("shadow", 0, top, w, y - top))
    page.y = y + 18 * s


def _attention(page, notices):
    s, w = page.s, page.width
    for notice in notices:
        tone = notice.get("tone", "amber")
        color, soft = tones()[tone]
        top, pad = page.y, 16 * s
        box = page.rect(0, top, w, 0, tk.PANEL, 12)
        edge = page.rect(0, top, 3 * s, 0, color, 1.5)
        x = pad + 26 * s
        page.items.append(("glyph", notice.get("glyph", "alert"), pad, top + pad, 16 * s, color))
        y = top + pad
        y += page.text_block(notice["title"], x, y, w - x - pad, 14, tk.TEXT) + 2 * s
        for line in notice.get("lines", ()):
            y += page.text_block(line, x, y, w - x - pad, 12.5, tk.MUTED) + 2 * s
        if notice.get("locks"):
            cx = x
            y += 4 * s
            targets = notice.get("lock_actions", {})   # A lock with a section on this page takes you there.
            for label in notice["locks"]:
                target = targets.get(label)
                cw = page.button_width(label, 12, icon="lock") if target else page.chip_width(label, "amber")
                if cx + cw > w - pad and cx > x:
                    cx, y = x, y + 30 * s
                if target:
                    page.button(cx, y - 2 * s, label, "secondary", target, "", size=12, height=26, icon="lock")
                else:
                    page.chip(cx, y, label, "amber")
                cx += cw + 6 * s
            y += 29 * s
        if notice.get("action"):
            label, action, value = notice["action"]
            y += 4 * s
            page.button(x, y, label, "secondary", action, value, size=12.5, height=28)
            y += 28 * s
        y += pad
        box[4] = edge[4] = y - top
        page.y = y + 10 * s
    page.y += 8 * s


def _team(page, team):
    s, w = page.s, page.width
    if team.get("slim"):
        top, pad = page.y, 16 * s
        box = page.rect(0, top, w, 0, tk.PANEL, 14)
        page.items.append(("tile", pad, top + pad, 36 * s, "", "people", None))
        right = page.button_width(team["button"][0], icon="external") if team.get("button") else 0
        if team.get("chip"):
            right = page.chip_width(team["chip"], "amber")
        x, text_w = pad + 50 * s, w - pad * 2 - 50 * s - right - 12 * s
        y = top + pad - 2 * s
        y += page.text_block(team["title"], x, y, text_w, 14, tk.TEXT) + 1 * s
        for line in team.get("lines", ()):
            y += page.text_block(line, x, y, text_w, 12.5, tk.MUTED)
        for line in team.get("problems", ()):
            y += page.text_block(line, x, y, text_w, 12.5, tk.AMBER)
        y = max(y, top + pad + 36 * s) + pad
        if team.get("button"):
            label, action, value = team["button"]
            page.button(w - pad - right, top + (y - top - 30 * s) / 2, label, "secondary", action, value, icon="external")
        elif team.get("chip"):
            page.chip(w - pad - right, top + pad + 6 * s, team["chip"], "amber")
        box[4] = y - top
        page.y = y + 26 * s
        return
    _section(page, team)


def _nav(page, items):
    s, w, x = page.s, page.width, 0
    for label, action, value in items:
        bw = page.button_width(label, 12)
        if x + bw > w and x: x, page.y = 0, page.y + 34 * s
        x += page.button(x, page.y, label, "secondary", action, value, size=12, height=28) + 8 * s
    page.y += 28 * s + 16 * s


def _section(page, section):
    s, w = page.s, page.width
    if section.get("group_title"):
        page.y += 8 * s
        if section.get("group_id"): page.anchors[section["group_id"]] = page.y
        page.rect(0, page.y, w, 1 * s, tk.LINE)
        page.y += 12 * s
        page.y += page.text_block(section["group_title"], 0, page.y, w, 12, tk.TEAL, 1.35) + 6 * s
    page.y += 4 * s
    top = page.y
    if section.get("id"): page.anchors[section["id"]] = top
    add = section.get("add")
    add_w = page.button_width(add[0], icon="plus") if add else 0
    page.y += page.text_block(section["title"], 0, page.y, w - add_w - 12 * s, 17, tk.TEXT, 1.3) + 3 * s
    if section.get("description"):
        page.y += page.text_block(section["description"], 0, page.y, w - add_w - 12 * s, 12.5, tk.MUTED)
    if section.get("notices"):   # A blocking state, above the rows it blocks (UI audit 2.2.0, MW-9).
        page.y += 10 * s
        _attention(page, section["notices"])
        page.y -= 8 * s
    if add: page.button(w - add_w, top + 6 * s, add[0], "ghost", add[1], add[2], icon="plus")
    page.y += 12 * s
    rows = section.get("rows", ())
    if section.get("chips"):
        x = 0
        for label, action, value in section["chips"]:
            bw = page.button_width(label, 12.5, icon="plus")
            if x + bw > w and x: x, page.y = 0, page.y + 36 * s
            x += page.button(x, page.y, label, "secondary", action, value, size=12.5, icon="plus") + 8 * s
        page.y += 30 * s + 10 * s
    if section.get("lock"):   # A section a policy turned off: why, in its place (a managed setting's lock line).
        page.items.append(("glyph", "lock", 0, page.y + 2.5 * s, 12 * s, tk.AMBER))
        page.y += page.text_block(section["lock"], 18 * s, page.y, w - 18 * s, 12, tk.AMBER) + 8 * s
    if not rows:
        if section.get("empty"):
            page.y += page.text_block(section["empty"], 0, page.y, w, 12.5, tk.MUTED) + 8 * s
        page.y += 22 * s
        return
    box_top = page.y
    box = page.rect(0, box_top, w, 0, tk.PANEL, 16)
    y = box_top
    for index, row in enumerate(rows):
        if index and rows[index - 1].get("kind") != "divider":
            page.rect(18 * s, y, w - 36 * s, 1 * s, tk.LINE)
        y = _row(page, row, y)
    box[4] = y - box_top
    page.y = y + 30 * s


def _row(page, row, top):
    kind = row.get("kind", "connection")
    if kind == "divider":
        s, pad = page.s, 18 * page.s
        y = top + 14 * s
        y += page.text_block(row["label"], pad, y, page.width - 2 * pad, 11.5, tk.MUTED, 1.3)
        return y + 4 * s
    if kind == "switch":
        return _switch_row(page, row, top)
    s, w, pad = page.s, page.width, 18 * page.s
    narrow = w < NARROW * s
    has_tile = row.get("tile") is not None or row.get("glyph")
    x = pad + (54 * s if has_tile else 0)
    if has_tile:
        page.items.append(("tile", pad, top + pad, 40 * s, row.get("tile") or "", row.get("glyph"), row.get("dot")))
    # Right side: chip (wide pages), then the row's buttons.
    buttons = row.get("buttons", ())
    right = sum(30 * s + 4 * s for _ in row.get("icons", ())) + sum(page.button_width(b[0]) + 8 * s for b in buttons)
    chip = row.get("chip")
    chip_w = page.chip_width(chip[0], chip[1], spinner=chip[2]) if chip else 0
    if chip and not narrow:
        right += chip_w + 10 * s
    text_w = w - x - pad - right
    # Controls too wide to leave the text its column (a connected app's chip and buttons on a mid-width page) go under
    # the text, left-aligned and wrapping, so the sentence never wraps into a sliver.
    stacked = right > 0 and text_w < MIN_TEXT * s
    if stacked:
        text_w, narrow = w - x - pad, True
    y = top + pad - 1 * s
    name_w = min(page.measure(row["name"], 15), text_w)
    name_rows = page.lines(row["name"], text_w, 15)
    y += page.text_block(row["name"], x, y, text_w, 15, tk.TEXT, 1.35)
    if row.get("tag"):
        tag_w = page.chip_width(row["tag"], "muted", 11)
        if len(name_rows) == 1 and name_w + 8 * s + tag_w <= text_w:
            page.chip(x + name_w + 8 * s, y - 15 * s * 1.35 + 0.5 * s, row["tag"], "muted", 11)
        else:
            page.chip(x, y + 2 * s, row["tag"], "muted", 11)
            y += 25 * s
    if chip and narrow:
        page.chip(x, y + 3 * s, chip[0], chip[1], spinner=chip[2])
        y += 28 * s
    line_w = text_w if not narrow else w - x - pad
    lines = row.get("lines", ())
    if not narrow and right and any(len(page.lines(line, text_w, 12.5)) > 1 for line in lines):
        # A line that would wrap in the column beside the chip and buttons: the row's text goes under them, at the
        # full width, instead of a squeezed column (UI/UX audit 2.2.0, PE-1).
        y, line_w = max(y, top + pad - 5 * s + 30 * s + 6 * s), w - x - pad
    for line in lines:
        y += page.text_block(line, x, y, line_w, 12.5, tk.MUTED) + 1 * s
    facts = row.get("facts", ())
    if facts:
        y += 6 * s
        fx, line = x, 20 * s   # A line of facts is as tall as its tallest, wrapped, fact (break-it P1-21 M1).
        for glyph, label, tone in facts:
            fw = 20 * s + page.measure(label, 12)
            if fx + fw > w - pad and fx > x:
                fx, y, line = x, y + line + 2 * s, 20 * s
            color = tones()[tone][0] if tone != "muted" else tk.MUTED
            page.items.append(("glyph", glyph, fx, y + 2.5 * s, 12 * s, color))
            line = max(line, page.text_block(label, fx + 18 * s, y, max(40 * s, w - fx - pad - 18 * s), 12, color) + 2 * s)
            fx += fw + 16 * s
        y += line
    if row.get("choices"):   # One value of a few (Workers at once): a button each below the text, the chosen one primary.
        y += 10 * s
        cx = x
        for label, action, value, chosen in row["choices"]:
            bw = page.button_width(label, 12.5)
            if cx + bw > w - pad and cx > x:   # Wraps on a narrow page.
                cx, y = x, y + 36 * s
            page.button(cx, y, label, "primary" if chosen else "secondary", action, value, size=12.5, height=28)
            cx += bw + 8 * s
        y += 28 * s
    if row.get("fix"):
        label, action, value = row["fix"]
        y += 8 * s
        page.button(x, y, label, "secondary", action, value, size=12.5, height=28)
        y += 28 * s
    if stacked:
        y = _controls_below(page, row, buttons, x, y + 10 * s)
    bottom = max(y, top + pad + 40 * s) + pad
    if stacked:
        return bottom
    # Right side, top-aligned with the name.
    rx = w - pad
    spots = []   # Placed from the right edge, added left to right: Tab follows reading order.
    for glyph, action, value, tip in reversed(row.get("icons", ())):
        rx -= 30 * s
        spots.append((page.icon_button, (rx, top + pad - 5 * s, glyph, action, value, tip)))
        rx -= 4 * s
    for label, action, value, style in reversed(buttons):
        rx -= page.button_width(label)
        spots.append((page.button, (rx, top + pad - 5 * s, label, style, action, value)))
        rx -= 8 * s
    for place, args in reversed(spots):
        place(*args)
    if chip and not narrow:
        page.chip(rx - chip_w - 2 * s, top + pad + 0.5 * s, chip[0], chip[1], spinner=chip[2])
    return bottom


def _controls_below(page, row, buttons, x, y):
    """A stacked row's buttons and icons, in order, from ``x`` at ``y``, wrapping to the row's width; returns the bottom."""
    s, right_edge = page.s, page.width - 18 * page.s
    bx = x
    for label, action, value, style in buttons:   # The order they have beside the text: buttons, then icons.
        bw = page.button_width(label)
        if bx + bw > right_edge and bx > x:
            bx, y = x, y + 38 * s
        page.button(bx, y, label, style, action, value)
        bx += bw + 8 * s
    for glyph, action, value, tip in row.get("icons", ()):
        if bx + 30 * s > right_edge and bx > x:
            bx, y = x, y + 38 * s
        page.icon_button(bx, y, glyph, action, value, tip)
        bx += 34 * s
    return y + 30 * s


def _switch_row(page, row, top):
    s, w, pad = page.s, page.width, 18 * page.s
    sw, sh = 40 * s, 22 * s
    text_w = w - 2 * pad - sw - 20 * s
    y = top + pad - 1 * s
    title_rows = page.lines(row["name"], text_w, 14)
    title_w = page.measure(row["name"], 14) if len(title_rows) == 1 else text_w
    y += page.text_block(row["name"], pad, y, text_w, 14, tk.TEXT if row.get("enabled", True) else tk.MUTED, 1.4)
    if row.get("chip"):
        label, tone, spin = row["chip"]
        page.chip(pad + title_w + 8 * s, y - 14 * s * 1.4 + 1 * s, label, tone, spinner=spin)
    for line in row.get("lines", ()):
        y += page.text_block(line, pad, y, text_w, 12.5, tk.MUTED) + 1 * s
    for glyph, label, tone in row.get("facts", ()):
        y += 6 * s
        color = tk.MUTED if tone == "muted" else tones()[tone][0]
        page.items.append(("glyph", glyph, pad, y + 2.5 * s, 12 * s, color))
        y += page.text_block(label, pad + 18 * s, y, text_w - 18 * s, 12, color)
    if row.get("lock"):
        y += 6 * s
        page.items.append(("glyph", "lock", pad, y + 2.5 * s, 12 * s, tk.AMBER))
        y += page.text_block(row["lock"], pad + 18 * s, y, text_w - 18 * s, 12, tk.AMBER)
    if row.get("warning"):
        y += 6 * s
        page.items.append(("glyph", "alert", pad, y + 2.5 * s, 12 * s, tk.AMBER))
        y += page.text_block(row["warning"], pad + 18 * s, y, text_w - 18 * s, 12, tk.AMBER)
    for label, action, value, style in row.get("buttons", ()):   # Under the text, as a link of its own.
        y += 6 * s
        page.button(pad, y, label, style, action, value, size=12.5, height=28)
        y += 28 * s
    enabled = row.get("enabled", True)
    page.items.append(("switch", w - pad - sw, top + pad, sw, sh, bool(row.get("on")), row["action"], row.get("value"), enabled))
    page.hit(w - pad - sw - 6 * s, top + pad - 6 * s, sw + 12 * s, sh + 12 * s, row["action"], row.get("value"), enabled)
    return max(y, top + pad + sh) + pad


# -- placing -------------------------------------------------------------------------------------------------

def _place(page, x0, y_top, region_w):
    s, height = page.s, page.y
    plan = Plan(scale=s, card=(x0, y_top - height, page.width, height))
    plan.anchors = {key: y_top - top for key, top in page.anchors.items()}   # A section's id -> its top, region y.
    ops, ui = plan.ops, page.ui

    def rect(x, top, w, h):
        return (x0 + x, y_top - top - h, w, h)

    ops.append(("page_bg",))
    for item in page.items:
        kind = item[0]
        if kind == "rect":
            _, x, top, w, h, color, radius = item
            ops.append(("shape", rect(x, top, w, h), color, radius))
            if color is tk.PANEL or color is tk.CARD:
                ops.insert(len(ops) - 1, ("shape", (x0 + x - 1, y_top - top - h - 1, w + 2, h + 2), kit.EDGE, radius + 1))
        elif kind == "shadow":
            _, x, top, w, h = item
            for depth, alpha in ((8, 0.05), (4, 0.08)):
                d = depth * s
                ops.append(("shape", (x0 + x - d, y_top - top - h - d - 2 * s, w + 2 * d, h + 2 * d), tk.shade(alpha), 16 * s + d))
        elif kind == "text":
            _, line, x, top, size, leading, color = item
            ops.append(("text", line, x0 + x, y_top - top - leading / 2 - 0.36 * size, size, color))
        elif kind == "button":
            _, x, top, w, h, label, style, action, value, enabled, size, icon = item
            ops.append(("pbutton", rect(x, top, w, h), label, style, _state(ui, action, value, enabled), size, icon))
        elif kind == "iconbtn":
            _, x, top, side, glyph, action, value = item
            ops.append(("iconbtn", rect(x, top, side, side), glyph, _state(ui, action, value, True)))
        elif kind == "chip":
            _, x, top, w, h, label, tone, size, spinner = item
            ops.append(("chip", rect(x, top, w, h), label, tone, size, spinner))
        elif kind == "tile":
            _, x, top, side, letter, glyph, dot = item
            ops.append(("tile", rect(x, top, side, side), letter, glyph, dot))
        elif kind == "glyph":
            _, name, x, top, size, color = item
            ops.append(("glyph", name, rect(x, top, size, size), color))
        elif kind == "switch":
            _, x, top, w, h, on, action, value, enabled = item
            ops.append(("switch", rect(x, top, w, h), on, _state(ui, action, value, enabled)))
        elif kind == "paint":
            _, name, x, top, w, h = item
            ops.append(("paint", name, rect(x, top, w, h)))
        elif kind == "mark":
            _, x, top, side = item
            ops.append(("mark", rect(x, top, side, side)))
    for x, top, w, h, action, value in page.hits:
        plan.hits.append((rect(x, top, w, h), action, value))
    plan.focus_order = list(page.focus)
    plan.tips = dict(page.tips)
    plan.tip_places = dict(page.tip_places)
    plan.animated = any(op[0] == "chip" and op[5] for op in ops)
    connect_settle.tracker(ui, connect_settle.AI_PROVIDERS).drawn(plan.hits)   # Where connection controls are now.
    return plan


def press_lands(ui, x, y, target=None):
    """Whether a press at (x, y) on ``target`` may land on the page (``connect_settle``)."""
    return connect_settle.tracker(ui, connect_settle.AI_PROVIDERS).lands(x, y, action=target[0] if target else None)


__all__ = ["layout", "MAX_WIDTH", "PAGE_BG", "TONES"]
