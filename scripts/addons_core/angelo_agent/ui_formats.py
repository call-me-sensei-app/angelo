# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dates, times, numbers and sizes as Angelo's interface shows them, in every language.

Blender has no locale date or number API, so each format is one a translator can make right and that reads the same
everywhere: a date is a whole template per month (``"{day} November {year}"``: a translation reorders it, inflects the
month or writes ``{year}年11月{day}日``; never 11/05 against 05/11), a time is the 24-hour clock, a fraction uses the
language's decimal mark (a translatable "." with the context "Decimal separator": "8,4" in German and French) and a
size is a number in a translatable unit template (``"{value} MB"``). Drawing code formats through here, never with
``strftime`` or a ``"%.1f MB"`` of its own (``test_native_ui_lints``). Text a model reads keeps its own fixed formats
and is never translated.

    format_date(epoch) -> str          "5 November 2026" in the interface language; "" when the platform cannot say
    format_time(epoch) -> str          "18:20"
    format_date_time(epoch) -> str     "5 November 2026, 18:20"
    format_clock(epoch, now=None)      the time alone today, else the date and time
    format_day(year, month, day)       "26 November 2026": a calendar day (no clock), in the interface language
    format_decimal(value, places=1)    "8.4" with the language's decimal mark
    format_significant(value, 3)       "70.1", "1250", "0.0125": three significant digits, the language's mark
    format_bytes(count) -> str         "940 bytes", "8.4 KB", "212 MB", "1.8 GB": one decimal below ten
    format_pixels(size) -> str         a texture size: "1K" for 1024, "1.5K" for 1536, "512" below
    format_list(items) -> str          "A, B, C" with the language's list mark ("A、B、C" in Japanese)
"""

import math
import time

from .ui_text import iface_, n_, plural_

MONTHS = (n_("{day} January {year}"), n_("{day} February {year}"), n_("{day} March {year}"),
          n_("{day} April {year}"), n_("{day} May {year}"), n_("{day} June {year}"), n_("{day} July {year}"),
          n_("{day} August {year}"), n_("{day} September {year}"), n_("{day} October {year}"),
          n_("{day} November {year}"), n_("{day} December {year}"))
DATE_TIME = n_("{date}, {time}")
PIXELS = n_("{count}K")   # A texture's size in thousands of pixels, as artists write it: 1K, 2K, 4K.
LIST_ITEM = n_("{list}, {item}")   # One more item at a list's end: "{list}、{item}" in Japanese, "{list}، {item}" in Arabic.
UNITS = ((1 << 30, n_("{value} GB")), (1 << 20, n_("{value} MB")), (1 << 10, n_("{value} KB")))


def _local(epoch):
    try:
        return time.localtime(epoch)
    except (OverflowError, OSError, ValueError, TypeError):
        return None


def format_date(epoch):
    moment = _local(epoch)
    if moment is None:
        return ""
    return iface_(MONTHS[moment.tm_mon - 1], day=str(moment.tm_mday), year=str(moment.tm_year))


def format_day(year, month, day):
    """A calendar day with no clock (a date a person typed, a sky's date): "" for a month outside 1-12."""
    if not 1 <= month <= 12:
        return ""
    return iface_(MONTHS[month - 1], day=str(day), year=str(year))


def format_time(epoch):
    moment = _local(epoch)
    return "" if moment is None else "%02d:%02d" % (moment.tm_hour, moment.tm_min)


def format_date_time(epoch):
    date, clock = format_date(epoch), format_time(epoch)
    return iface_(DATE_TIME, date=date, time=clock) if date else ""


def format_clock(epoch, now=None):
    """The time alone when ``epoch`` is today, else the date and the time; "" when the platform cannot convert it."""
    moment, today = _local(epoch), _local(time.time() if now is None else now)
    if moment is None or today is None:
        return ""
    return format_time(epoch) if moment[:3] == today[:3] else format_date_time(epoch)


def format_decimal(value, places=1):
    """``value`` rounded to ``places`` decimals, written with the interface language's decimal mark."""
    text = "%.*f" % (places, value)
    return text.replace(".", iface_(".", "Decimal separator")) if places > 0 else text   # "," in German, French...


def format_significant(value, digits=3):
    """``value`` to ``digits`` significant digits, never in exponent form ("%.3g" wrote 1000 W as "1e+03"), trailing
    zeros dropped, with the interface language's decimal mark: 70.1, 1250, 0.0125, 2."""
    if value == 0 or value != value:   # Zero, or not a number.
        return "0"
    places = max(0, digits - 1 - math.floor(math.log10(abs(value))))
    text = "%.*f" % (places, round(value, places))
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", iface_(".", "Decimal separator"))


def format_list(items):
    """``items`` as one list with the interface language's list mark, one ``LIST_ITEM`` at a time (so a right-to-left
    language keeps its reading order); "-" when there are none."""
    items = [str(item) for item in items]
    if not items:
        return "-"
    text = items[0]
    for item in items[1:]:
        text = iface_(LIST_ITEM, list=text, item=item)
    return text


def format_bytes(count):
    count = max(0, int(count))
    for limit, template in UNITS:
        if count >= limit:
            value = count / limit
            return iface_(template, value=format_decimal(value) if value < 9.95 else str(round(value)))
    return plural_(count, "{count} byte", "{count} bytes")


def format_pixels(size):
    if size < 1024:
        return str(size)
    count = str(size // 1024) if size % 1024 == 0 else format_decimal(size / 1024)
    return iface_(PIXELS, count=count)
