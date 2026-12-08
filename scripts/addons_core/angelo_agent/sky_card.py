# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky and Sun card (``card_host``): a physical sky for a place, a date and a moment, in one click.

Contract: doc/angelo/sky_atmosphere.rst, "The card". Opened by ``angelo.sky`` from the chat bar's + menu and F3 (the
operator's EXEC path is the agent's). Drawn with ``card_kit``:

* **compose** (in the 3D view's corner that covers least of the camera frame, ``card_keep_clear``; it takes the keys but
  draws no scrim; where every corner would hide more than a quarter of the frame it opens folded to its title bar,
  ``card_fold``, and its title bar drags it): **Location** (a city from Angelo's list, or "latitude, longitude"),
  **Date** (typed in the language's own order, ``sky_card_dates.DATE_ENTRY``), **When** (a moment, or a clock time),
  **Clouds** and **Haze** (segments, or a list when a label would not fit); under them the date, the sun's
  elevation, its compass direction and the local time, worked out as they change (``sky_spec.resolve``); **Take Off**
  when a sky is on. The sky is shown live while the card is open (``sky_preview``): Cancel, Esc or closing puts
  back what was there; Apply is one Undo step, and the preview never comes back with Undo or Redo
  (``sky_preview.settle``).
* **done / failed** (corner): where the sun is, or the reason.

Everything Blender is imported inside the functions that need it, so the card's state and layout are host-tested.
"""

import datetime as _dt

from . import (card_fold, card_keep_clear as keep, card_kit as kit, screen_rects,
               sky_card_weather as weather, sky_preview, sky_spec, ui_kit_field as field)
from .sky_card_dates import (date_hint, date_text, date_words,  # noqa: F401  (tests read them here)
                             parse_date, parse_place)
from .ui_formats import format_decimal
from .ui_text import iface_, is_rtl, n_

WIDTH, MIN_WIDTH, CORNER_WIDTH = 520, 380, 380
# Below this 3D view height (times the interface scale) the card leaves out its subtitle and the toggles' captions, so
# more of the live sky stays in view (2.2.0 UI/UX audit, LS-3).
COMPACT_HEIGHT = 800
# The person's own choice to fold or open the card, kept for the session as it closes and opens again
# (card_fold.Fold; None: the keep-clear rule decides as it opens).
SESSION = {"folded": None}
TITLE = n_("Sky and Sun")
SUBTITLE = n_("A physical sky for a place, a date and a time, with clouds and haze, the same in EEVEE and Cycles.")
TAKE_OFF_WHY = n_("Take Off puts your World back.")
# "Location" is the field: the place on Earth the sky is for. Its own context, so it is never the verb "Place" (the
# Lights card's button) nor an object's position ("Location" in Blender's and Detail Keys' contexts: "Position" in
# German) (2.2.0 UI/UX audit, LS-1).
LOCATION = n_("Location", "Place on Earth")
DATE, WHEN, TIME, CLOUDS, HAZE = n_("Date"), n_("When"), n_("Time"), n_("Clouds"), n_("Haze")
PLACE_HINT = n_("A city, or latitude, longitude")
DATE_WRONG = n_("A date as {hint}")
TIME_HINT = n_("HH:MM")
# A no-break space keeps "240° (SW)" on one line in every language (2.2.0 UI/UX audit, LS-14).
SUN_LINE = n_("{date}, {time} local time: the sun {elevation}° above the horizon, from {azimuth}°\u00a0({compass})")
SUN_BELOW = n_("{date}, {time} local time: the sun {elevation}° below the horizon")
NO_TZ = n_("No time-zone database here: standard time, without daylight saving")
APPLY, TAKE_OFF, CANCEL, CLOSE = n_("Apply"), n_("Take Off"), n_("Cancel"), n_("Close")
DONE = n_("Sky over {place}")
DONE_DETAIL = n_("{time} on {date}: the sun {elevation}° up")
CLEARED = n_("Sky taken off: your World is back")
FAILED = n_("The sky wasn't applied")
COMPASS = (n_("N"), n_("NE"), n_("E"), n_("SE"), n_("S"), n_("SW"), n_("W"), n_("NW"))
MOMENT_LABELS = {"MIDNIGHT": n_("Midnight", "Angelo"), "DAWN": n_("Dawn", "Angelo"), "DUSK": n_("Dusk", "Angelo"),
                 "BLUE_HOUR_MORNING": n_("Blue Hour (Morning)", "Angelo"), "SUNRISE": n_("Sunrise", "Angelo"),
                 "GOLDEN_HOUR_MORNING": n_("Golden Hour (Morning)", "Angelo"), "MORNING": n_("Morning", "Angelo"),
                 "NOON": n_("Noon", "Angelo"), "AFTERNOON": n_("Afternoon", "Angelo"),
                 "GOLDEN_HOUR": n_("Golden Hour", "Angelo"), "SUNSET": n_("Sunset", "Angelo"),
                 "BLUE_HOUR": n_("Blue Hour", "Angelo"), "TIME": n_("At a Time", "Angelo")}   # As sky_ui's items.
CLOUD_LABELS = {"CLEAR": n_("Clear", "Angelo"), "FEW": n_("Few", "Angelo"), "SCATTERED": n_("Scattered", "Angelo"),
                "BROKEN": n_("Broken", "Angelo"), "OVERCAST": n_("Overcast", "Angelo")}
HAZE_LABELS = {"CLEAR": n_("Clear", "Angelo"), "LIGHT": n_("Light Haze", "Angelo"), "HAZY": n_("Hazy", "Angelo"),
               "MIST": n_("Mist", "Angelo"), "FOG": n_("Fog", "Angelo")}
NIGHT = n_("Stars and Moon at Night")
NIGHT_WHY = n_("The moon for the date, with its phase and its light, and the stars as night falls")
THROUGH = n_("Through the Day")
THROUGH_WHY = n_("The sun moves from {start} to {end} across frames {first} to {last}")
UNTIL = n_("Until")
WARN, ERROR = "warn", "error"   # i18n: notice kinds (ui_kit_status), never shown
MOMENTS = sky_spec.MOMENT_ORDER + ("TIME",)
def compass(azimuth):
    return COMPASS[int((azimuth % 360.0) / 45.0 + 0.5) % 8]


class SkyCard(kit.BaseCard):
    kind, priority, cancel_action, default_action, outside_dismisses = "sky", 50, "close", None, False
    # Apply, Add Key and Take Off write the scene it was opened for, only while its window shows it (card_scene).
    scene_actions = frozenset({"apply", "key", "take_off"})
    drag_action = "move"   # Its title bar (card_kit_header.title_handle).

    def __init__(self, applied=None, today=None, frames=(1, 250), current=None, scene=None):
        """``applied``: the request on the scene now, or None; ``frames``: the scene's frame range; ``current``: its
        frame (a keyed sky shows its key at or before it); ``scene``: the scene the card is for."""
        self.phase, self.error, self._cancel_told, self.applied = "compose", "", False, applied
        self.current = frames[0] if current is None else current
        applied, self.keyed_frames = weather.keyed_start(applied, self.current)   # A keyed sky: its key here.
        applied = applied or {}
        place = applied.get("place", {})
        place_text = place.get("city") or ("%g, %g" % (place["latitude"], place["longitude"])
                                           if "latitude" in place else "Lisbon")
        self.today = today or _dt.date.today()
        self.place = field.FieldState(text=place_text)
        self.date = field.FieldState(text=date_text(applied.get("date", self.today.isoformat())))
        self.time = field.FieldState(text=applied.get("time", "12:00"))
        self.moment = "TIME" if "time" in applied else applied.get("moment", "GOLDEN_HOUR")
        self.clouds = applied.get("clouds", "CLEAR") if isinstance(applied.get("clouds"), str) else "CLEAR"
        self.haze = applied.get("haze", "CLEAR") or "CLEAR"
        self.moment_open = self.until_open = False
        self.night = applied.get("night", "AUTO") != "OFF"
        weather.start(self, applied)
        animate = applied.get("animate") or {}
        self.through, self.until = bool(animate), animate.get("to", "SUNSET")
        self.frames = tuple(animate.get("frames", frames))
        self.receipt, self._version = None, 0
        self.open_choice = self.frame = self.anchor = None   # Open choice list, camera frame rect, drag top-left.
        self.fold = card_fold.Fold(SESSION["folded"])   # Folded to its title bar, and its corner (card_fold).
        self.screen = keep.NOTHING             # The view's overlays and edges (card_keep_clear.view_screen).
        # The whole keyed request goes back, never one key; bound to the scene ``applied`` is from.
        self.live = sky_preview.Preview(self.applied, self.today, scene)

    @property
    def modal(self):
        """Open, it owns the 3D view and its keys; folded to its title bar, it is a corner card, so the scene under the
        sky can be orbited and picked."""
        return self.phase == "compose" and not self.fold.folded

    def version(self):
        """Read as the card is drawn: the camera frame is measured in the card's own 3D view then."""
        compose = self.phase == "compose"
        self.frame = screen_rects.camera_frame() if compose else None
        self.screen = keep.view_screen(()) if compose else keep.NOTHING
        return (self._version, self.phase, self.moment, self.moment_open, self.clouds, self.haze, self.place.text,
                self.date.text, self.time.text, self.place.editing, self.date.editing, self.time.editing, self.night,
                self.through, self.until, self.until_open, self.open_choice, self.frame, self.screen, self.fold.folded,
                self.anchor, self.look, self.look_open, self.star, self.star_open)

    def _anchored(self, region_w, region_h):
        """Where the person dragged the card, placing it there (card_fold.layout's ``anchored``), or None: its
        corner. Builder.place keeps it in view."""
        return None if self.anchor is None else (lambda built: built.place(self.anchor[0], self.anchor[1], False, (region_w, region_h)))

    def drag(self, x, top):
        """Dragged by its title bar (card_host_input.dragged): its top-left goes to ``(x, top)`` and stays there."""
        self.anchor = (x, top)

    def opened(self, host):
        self.live.start(host, self.preview_request)

    def closed(self, how):
        if self.phase == "compose":   # Closed without Apply: what was on the scene goes back.
            self.live.restore()

    def preview_request(self):
        """The still sky the choices give (the start of a run through the day), or on a keyed sky the keys with the
        choices as the current frame's key; None while the choices are not valid."""
        try:
            request = self.request(key=bool(self.keyed_frames) and not self.through)
        except sky_spec.SkyError:
            return None
        request.pop("animate", None)
        return request

    def later_moments(self):
        """The moments Through the day can run to: those after When (every one after a clock time)."""
        order = sky_spec.MOMENT_ORDER
        return order[order.index(self.moment) + 1:] if self.moment in order else order

    def _until_ready(self):
        return (self.phase == "compose" and not self.fold.folded and getattr(self, "through", True)
                and (not hasattr(self, "moment") or bool(self.later_moments())))

    def request(self, key=False):
        """The ``sky_system.apply`` request the card's choices make (``key``: as a key at the current frame); SkyError
        when one is not valid."""
        place = parse_place(self.place.text)
        if place is None:
            raise sky_spec.SkyError(iface_(PLACE_HINT), code="VALIDATION")
        date = parse_date(self.date.text)
        if date is None:
            raise sky_spec.SkyError(iface_(DATE_WRONG, hint=date_hint()), code="VALIDATION")
        request = dict(weather.fields(self), place=place, date=date)
        if self.look == "NONE":
            request["clouds"] = self.clouds
            if self.haze != "CLEAR":
                request["haze"] = self.haze
        if self.moment == "TIME":
            request["time"] = self.time.text.strip()
        else:
            request["moment"] = self.moment
        request["night"] = "AUTO" if self.night else "OFF"
        if self.through:   # The run keeps what the person did not change (a custom star), as a still sky does,
            merged = weather.still_request(self, request)   # but runs from a place, date and time: a directly
            if "sun" in merged:   # stated sun gives way to those the card shows (a run cannot move a stated sun).
                merged.pop("sun")
                merged.update({k: request[k] for k in ("place", "date", "time", "moment") if k in request})
            request = dict(merged, animate={"to": self.until, "frames": list(self.frames)})
        elif key:
            return weather.key_request(self, request)
        else:
            request = weather.still_request(self, request)
        return request

    def preview(self):
        """(line, warning) for the sun the card would put on: the key Key at Frame adds on a keyed sky (resolved as the
        keyed sky will have it), else the still sky Apply puts on; (None, the reason) when it is not valid."""
        if self.keyed_frames and not self.through:
            line = self._line(lambda: weather.key_shown(self, self.request(key=True)))
            if line[0]:
                return line
        return self._line(self.request)

    def ready(self):
        """(Apply possible, Key at Frame possible), each checked against its own request."""
        still = bool(self._line(self.request)[0])
        key = not self.through and bool(self._line(lambda: weather.key_shown(self, self.request(key=True)))[0])
        return still, key

    def _line(self, request_of):
        try:
            request = request_of()
            if "animate" in request:   # The whole run is checked, so Apply is offered only for one that works.
                from . import sky_animate
                sky_animate.samples(request, today=self.today)
            sky = sky_spec.resolve(request, today=self.today)
        except sky_spec.SkyError as error:
            return None, str(error)
        elevation, date = sky["apparent_elevation"], date_words(sky.get("local_date") or sky.get("date", ""))
        if "time" not in sky:   # A directly stated sun: no place, date or clock.
            return iface_(weather.SUN_STATED, elevation=format_decimal(elevation), azimuth="%.0f" % sky["azimuth"],
                          compass=iface_(compass(sky["azimuth"]))), ""
        if elevation >= 0:
            line = iface_(SUN_LINE, date=date, elevation=format_decimal(elevation), azimuth="%.0f" % sky["azimuth"],
                          compass=iface_(compass(sky["azimuth"])), time=sky["time"])
        else:
            line = iface_(SUN_BELOW, date=date, elevation=format_decimal(-elevation), time=sky["time"])
        return line, iface_(NO_TZ) if sky.get("offset_from") == "standard_time" else ""

    # -- layout --------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        from .update_card import corner_plan
        if self.phase == "compose":
            compact, (keep_clear, _objects, edges) = region_h < COMPACT_HEIGHT * scale, self.screen
            return card_fold.layout(self.fold, lambda s, f: self._compose(view, s, region_w, ui, compact, f),
                                    region_w, region_h, scale, (keep_clear, self.frame, edges), is_rtl(),
                                    anchored=self._anchored(region_w, region_h))
        return kit.fit(lambda size: corner_plan(self._result(view, size, region_w, ui), region_w, region_h),
                       region_w, region_h, scale)

    def _heading(self, b, icon, title, subtitle, buttons=1):
        """The icon, the title and the subtitle, clear of the ``buttons`` round header buttons at the top right."""
        from .card_kit_header import CLOSE_SIZE
        top = b.y
        b.icon(icon, b.pad, b.y, 40)
        text_x = b.pad + 54 * b.s
        text_w = b.width - text_x - b.pad - (24 if buttons < 2 else 2 * CLOSE_SIZE + 4) * b.s
        b.paragraph(title, 17, kit.TEXT, x=text_x, width=text_w, leading=1.3)
        if subtitle:
            b.paragraph(subtitle, 13, kit.MUTED, x=text_x, width=text_w, leading=1.45)
        b.y = max(b.y, top + 40 * b.s) + 14 * b.s
        b.header_bottom = b.y   # A scroll starts below the icon, never through it (card_kit_fit.auto_scroll).

    def folded_title(self):
        """The folded card's title: what the sky is for (card_fold.title: "Sky and Sun · Lisbon · Golden Hour")."""
        return card_fold.title(iface_(TITLE), [self.place.text.strip(), self._moment_text()]
                               + weather.words(self, CLOUD_LABELS, HAZE_LABELS))

    def _compose(self, view, scale, region_w, ui, compact=False, folded=False):
        width = min(WIDTH * scale, max(MIN_WIDTH * scale, region_w * 0.55), region_w - 40 * scale)
        b = kit.Builder(view, scale, width, ui, padding=24 if compact else 26)
        self._heading(b, "sky", self.folded_title() if folded else iface_(TITLE),
                      "" if compact or folded else iface_(SUBTITLE), buttons=2)
        # The title bar drags the card; folded, a click on it opens the card, as the chevron does (card_fold).
        b.title_handle(self.drag_action, b.y - 6 * b.s, click="expand" if folded else None)
        if folded:
            b.y -= 14 * b.s   # Only the title bar: no gap under it.
            return self._header_buttons(b, True)
        b.text_field("field", "place", self.place, placeholder=iface_(PLACE_HINT),
                     label=iface_(LOCATION, "Place on Earth"))
        b.gap(8)
        b.text_field("field", "date", self.date, placeholder=date_hint(), label=iface_(DATE))
        b.gap(8)
        b.select("moment_open", None, [(name, iface_(MOMENT_LABELS[name], "Angelo")) for name in MOMENTS],
                 self.moment, open=lambda: self.phase == "compose" and not self.fold.folded and self.moment_open,
                 label=iface_(WHEN), option_action="moment", close_action="moment_close")
        if self.moment == "TIME":
            b.gap(8)
            b.text_field("field", "time", self.time, placeholder=iface_(TIME_HINT), label=iface_(TIME))
        b.gap(8)
        weather.draw(b, self)
        if self.look == "NONE":
            b.gap(10)
            b.paragraph(iface_(CLOUDS), 12.5, x=b.pad + 2 * b.s)
            b.gap(4)
            if b.choice("clouds", [(n, iface_(CLOUD_LABELS[n], "Angelo")) for n in sky_spec.CLOUD_ORDER], self.clouds,
                        "choice_open", open=lambda: self.phase == "compose" and not self.fold.folded
                        and self.look == "NONE" and self.open_choice == "clouds",
                        close_action="choice_close") and self.open_choice == "clouds":
                self.open_choice = None
            b.gap(8)
            b.paragraph(iface_(HAZE), 12.5, x=b.pad + 2 * b.s)
            b.gap(4)
            if b.choice("haze", [(n, iface_(HAZE_LABELS[n], "Angelo")) for n in sky_spec.HAZE_ORDER], self.haze,
                        "choice_open", open=lambda: self.phase == "compose" and not self.fold.folded
                        and self.look == "NONE" and self.open_choice == "haze",
                        close_action="choice_close") and self.open_choice == "haze":
                self.open_choice = None
        b.gap(10)
        b.toggle("night", None, iface_(NIGHT), self.night, caption="" if compact else iface_(NIGHT_WHY))
        b.gap(6)
        b.toggle("through", None, iface_(THROUGH), self.through,
                 caption="" if compact else iface_(THROUGH_WHY, start=self._moment_text(),
                                                   end=iface_(MOMENT_LABELS[self.until], "Angelo"),
                                                   first=self.frames[0], last=self.frames[1]))
        if self.through:
            b.gap(8)
            until = [(name, iface_(MOMENT_LABELS[name], "Angelo")) for name in self.later_moments()]
            b.select("until_open", None, until, self.until, open=lambda: self._until_ready() and self.until_open,
                     available=self._until_ready, label=iface_(UNTIL), option_action="until", close_action="until_close")
        b.gap(10)
        line, warning = self.preview()
        if line:
            b.paragraph(line, 12.5, kit.MUTED)
        if self.keyed_frames:
            b.paragraph(weather.keyed_line(self), 12.5, kit.MUTED)
        if warning:
            b.gap(4)
            b.notice(WARN, warning)
        if self.error:
            b.gap(10)
            b.notice(ERROR, self.error)
        if self.applied:   # Said only where Take Off is (2.2.0 UI/UX audit, LS-7).
            b.gap(10)
            b.paragraph(iface_(TAKE_OFF_WHY), 12, kit.MUTED)
        b.gap(18)
        left = [("take_off", None, iface_(TAKE_OFF), "secondary", True)] if self.applied else ()
        keyed, (still_ok, key_ok) = bool(self.keyed_frames), self.ready()   # Key: primary on a keyed sky.
        b.buttons([("close", None, iface_(CANCEL), "secondary", True),
                   ("key", None, iface_(weather.KEY, frame=self.current), "primary" if keyed else "secondary", key_ok),
                   ("apply", None, iface_(APPLY), "secondary" if keyed else "primary", still_ok)], left=left)
        return self._header_buttons(b, False)

    def _header_buttons(self, b, folded):
        """The chevron and the x at the top right, added last so Tab reaches them after the choices."""
        b.collapse_button("collapse", folded)
        b.close_button("close")
        return b

    def _result(self, view, scale, region_w, ui):
        b = kit.Builder(view, scale, min(CORNER_WIDTH * scale, region_w - 40 * scale), ui, padding=22)
        receipt = self.receipt or {}
        shown = receipt.get("shown") or {}   # One sky's place, date, clock and sun together (sky_spec.shown).
        if self.phase == "done" and receipt.get("applied") and "time" not in shown:   # A directly stated sun.
            self._heading(b, "check", iface_(TITLE), iface_(weather.SUN_STATED,
                                                           elevation=format_decimal(shown.get("sun_elevation", 0.0)),
                                                           azimuth="%.0f" % shown.get("azimuth", 0.0),
                                                           compass=iface_(compass(shown.get("azimuth", 0.0)))))
        elif self.phase == "done" and receipt.get("applied"):
            self._heading(b, "check", iface_(DONE, place=shown.get("place", "")),
                          iface_(DONE_DETAIL, time=shown.get("time", ""),
                                 date=date_words(shown.get("local_date") or shown.get("date", ""))
                                 or shown.get("date", ""),
                                 elevation=format_decimal(shown.get("sun_elevation", 0.0))))
        elif self.phase == "done":
            self._heading(b, "check", iface_(CLEARED), "")
        else:
            self._heading(b, "alert", iface_(FAILED), self.error)
        if self.phase == "done" and weather.unshown_text(receipt):
            b.notice(WARN, weather.unshown_text(receipt))
        b.buttons([("close", None, iface_(CLOSE), "primary", True)])
        b.close_button("close")
        return b

    def _moment_text(self):
        """When, as the person chose it: the moment's name, or the clock time."""
        return self.time.text.strip() if self.moment == "TIME" else iface_(MOMENT_LABELS[self.moment], "Angelo")

    # -- input ---------------------------------------------------------------------------------------------
    def _fields(self):
        return {"place": self.place, "date": self.date, "time": self.time}

    def _close_lists(self, clear_edits=False):
        self.moment_open = self.until_open = self.look_open = self.star_open = False
        self.open_choice = None
        if clear_edits:
            for fs in self._fields().values():
                fs.editing = False

    def key_event(self, event, host):
        if self.phase != "compose" or self.fold.folded:
            return False
        if (self.moment_open or (self._until_ready() and self.until_open) or getattr(self, "look_open", False)
                or getattr(self, "star_open", False) or (getattr(self, "look", "NONE") == "NONE" and self.open_choice)):
            if event.type in {'ESC', 'TAB'}:
                self._close_lists()
                self._version += 1
            return True   # An open dropdown owns every key (never edits a focused field beneath it).
        editing = next((fs for fs in self._fields().values() if fs.editing), None)
        if editing is None:
            return False
        import bpy
        outcome = field.handle_event(editing, event, clipboard=lambda: bpy.context.window_manager.clipboard)
        if outcome in {"submit", "cancel"}:
            editing.editing = False
        elif outcome is None:
            return False
        editing.text = editing.text[:80]
        self._version += 1
        self.live.changed()
        return True

    def act(self, action, value, host):
        weather.touch(self, action)
        if action == "field":
            self._close_lists()
            for name, fs in self._fields().items():
                fs.editing = name == value
        elif action == "paste":
            import bpy
            editing = next((fs for fs in self._fields().values() if fs.editing), self.place)
            field.paste(editing, (bpy.context.window_manager.clipboard or "").strip())
        elif action in {"moment_open", "until_open", "choice_open"}:
            keep = (not self.moment_open if action == "moment_open" else not self.until_open if action == "until_open"
                    else (None if self.open_choice == value else value))
            self._close_lists(clear_edits=True)
            if action == "moment_open":
                self.moment_open = keep
            elif action == "until_open":
                self.until_open = bool(keep and self._until_ready())
            else:
                self.open_choice = keep
        elif action in {"moment_close", "until_close", "choice_close"}:
            if action == "moment_close":
                self.moment_open = False
            elif action == "until_close":
                self.until_open = False
            elif value is None or self.open_choice == value:
                self.open_choice = None
        elif action == "moment":
            self.moment, self.moment_open = value, False
            later = self.later_moments()
            if not later:
                self.until_open = False
            elif self.until not in later:   # Until stays after When.
                self.until = later[-1]
        elif action == "night":
            self.night = not self.night
        elif action == "through":
            self.through, self.until_open = not self.through, False
        elif action == "key":
            self._apply(host, False, key=True)
        elif weather.act(self, action, value):
            pass
        elif action == "until":
            self.until, self.until_open = value, False
        elif action in {"clouds", "haze"}:
            setattr(self, action, value)
            self.open_choice = None
        elif action == "apply":
            self._apply(host, False)
        elif action == "take_off":
            self._apply(host, True)
        elif action in {"collapse", "expand"}:
            self.fold.toggle()
            SESSION["folded"] = self.fold.folded
            self._close_lists(clear_edits=True)
            self._version += 1
            host.redraw()
            return
        elif action in {"close", "dismiss"}:
            reason = self.live.refusal() if self.phase == "compose" and not self._cancel_told else None
            if reason:   # Cancel would keep the previewed sky: said on the card first; a second Cancel keeps it.
                self.error, self._cancel_told = reason, True
                self._version += 1
                host.redraw()
                return
            host.close("closed")
            return
        self._version += 1
        if self.phase == "compose" and not action.endswith("_close"):
            self.live.changed()
        host.redraw()

    def _apply(self, host, clear, key=False):
        import bpy
        from . import card_scene, sky_system
        scene = self.live.scene_of()
        if scene is None:   # The scene it opened on is gone: nothing to apply to, and no other scene is touched.
            host.close("closed")
            return
        held = getattr(self, "opened_scene", None)   # The scene card_host bound it to and lets it write (card_scene).
        if held is not None and held() is not scene:   # Never a scene the host did not let this click write.
            self.error = (iface_(card_scene.SCENE_CHANGED, scene=held().name) if held() is not None
                          else iface_(card_scene.SCENE_GONE))
            self._version += 1
            return
        try:
            self.receipt = sky_system.clear(scene) if clear else sky_system.apply(scene, self.request(key=key), today=self.today)
            self.live.stop()   # Its result stays; a refused request leaves the preview to put things back.
            bpy.ops.ed.undo_push(message="Sky and Sun")  # i18n: undo history entry, named in English
            self._close_lists(clear_edits=True)
            self.phase, self.error = "done", ""
        except sky_spec.SkyError as error:
            self.error = str(error)   # The sky's own refusal (English, as the agent reads it), with the fix.
