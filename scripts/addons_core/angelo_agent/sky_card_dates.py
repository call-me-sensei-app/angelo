# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky and Sun card's dates and places as typed (``sky_card``): a date in the language's own order, its hint and
its words, and a place as a city or "latitude, longitude". Pure Python: no Blender."""

import datetime as _dt
import re

from . import sky_places
from .ui_formats import format_day
from .ui_text import iface_, n_

# The order a date is typed in, as the language writes it: "{day}.{month}.{year}" in German. Its field letters are
# the hint ("TT.MM.JJJJ"). The sky's request keeps ISO (YYYY-MM-DD) whatever the language.
DATE_ENTRY = n_("{year}-{month}-{day}", "Date entry")
YEAR_LETTERS, MONTH_LETTERS, DAY_LETTERS = n_("YYYY", "Date entry"), n_("MM", "Date entry"), n_("DD", "Date entry")


_FIELD = re.compile(r"\{(year|month|day)\}")


def date_entry_template():
    return iface_(DATE_ENTRY, "Date entry")


def date_hint():
    return _fill_entry(date_entry_template(), iface_(YEAR_LETTERS, "Date entry"), iface_(MONTH_LETTERS, "Date entry"),
                       iface_(DAY_LETTERS, "Date entry"))


def _fill_entry(template, year, month, day):
    values = {"year": year, "month": month, "day": day}
    return _FIELD.sub(lambda m: values[m.group(1)], template)


def date_text(iso):
    """An ISO date as the language types it ("26.11.2026" in German); text that is not ISO as it is."""
    try:
        day = _dt.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso
    return _fill_entry(date_entry_template(), "%04d" % day.year, "%02d" % day.month, "%02d" % day.day)


def parse_date(text):
    """The ISO date for a typed one: in the language's order (any separators), or ISO; None when it is no date."""
    groups = re.findall(r"\d+", text or "")
    if len(groups) != 3:
        return None
    if len(groups[0]) == 4:   # ISO, in every language.
        order = ("year", "month", "day")
    else:
        order = tuple(_FIELD.findall(date_entry_template())) or ("year", "month", "day")
        if len(order) != 3:
            order = ("year", "month", "day")
    values = dict(zip(order, (int(g) for g in groups)))
    try:
        return _dt.date(values["year"], values["month"], values["day"]).isoformat()
    except (KeyError, ValueError):
        return None


def date_words(iso):
    """"26 November 2026" in the interface language, or "" for no date."""
    try:
        day = _dt.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    return format_day(day.year, day.month, day.day)


def parse_place(text):
    """A request ``place`` from the field: a listed city, or "latitude, longitude"; None when it is neither."""
    text = (text or "").strip()
    if sky_places.find(text) is not None:
        return {"city": text}
    parts = text.replace(";", ",").split(",")
    if len(parts) == 2:
        try:
            latitude, longitude = (float(part) for part in parts)
        except ValueError:
            return None
        if -90 <= latitude <= 90 and -180 <= longitude <= 180:
            return {"latitude": latitude, "longitude": longitude}
    return None
