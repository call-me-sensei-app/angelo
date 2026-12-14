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
    format_when(epoch, now=None)       always with its day: "Today 18:20", "Yesterday 18:20", or full date and time
    local_date(epoch) -> date | None   local calendar day using the OS time zone (Windows ignores process TZ)
    format_day(year, month, day)       "26 November 2026": a calendar day (no clock), in the interface language
    format_decimal(value, places=1)    "8.4" with the language's decimal mark
    format_significant(value, 3)       "70.1", "1250", "0.0125": three significant digits, the language's mark
    format_bytes(count) -> str         "940 bytes", "8.4 KB", "212 MB", "1.8 GB": one decimal below ten
    format_pixels(size) -> str         a texture size: "1K" for 1024, "1.5K" for 1536, "512" below
    format_list(items) -> str          "A, B, C" with the language's list mark ("A、B、C" in Japanese)
"""

import datetime
from functools import lru_cache
import math
import sys
import time

from .ui_text import iface_, n_, plural_

MONTHS = (n_("{day} January {year}"), n_("{day} February {year}"), n_("{day} March {year}"),
          n_("{day} April {year}"), n_("{day} May {year}"), n_("{day} June {year}"), n_("{day} July {year}"),
          n_("{day} August {year}"), n_("{day} September {year}"), n_("{day} October {year}"),
          n_("{day} November {year}"), n_("{day} December {year}"))
DATE_TIME = n_("{date}, {time}")
TODAY_AT = n_("Today {time}")   # A chat list row: the day is always said (format_when).
YESTERDAY_AT = n_("Yesterday {time}")
PIXELS = n_("{count}K")   # A texture's size in thousands of pixels, as artists write it: 1K, 2K, 4K.
LIST_ITEM = n_("{list}, {item}")   # One more item at a list's end: "{list}、{item}" in Japanese, "{list}، {item}" in Arabic.
UNITS = ((1 << 30, n_("{value} GB")), (1 << 20, n_("{value} MB")), (1 << 10, n_("{value} KB")))


@lru_cache(maxsize=1)
def _win_clock():
    import ctypes
    from ctypes import wintypes

    class SystemTime(ctypes.Structure):
        _fields_ = [(key, wintypes.WORD) for key in
                    ("year", "month", "weekday", "day", "hour", "minute", "second", "millisecond")]

    library = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = library.SystemTimeToTzSpecificLocalTimeEx
    convert.argtypes = (ctypes.c_void_p, ctypes.POINTER(SystemTime), ctypes.POINTER(SystemTime))
    convert.restype = wintypes.BOOL

    def from_epoch(epoch):
        utc = datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc)
        incoming = SystemTime(utc.year, utc.month, 0, utc.day, utc.hour, utc.minute, utc.second,
                              utc.microsecond // 1000)
        local = SystemTime()
        # NULL selects the current Windows time zone and its historical DST rules, not the CRT's TZ override.
        if not convert(None, ctypes.byref(incoming), ctypes.byref(local)):
            raise ctypes.WinError(ctypes.get_last_error())
        return local

    return from_epoch


def _local(epoch):
    if type(epoch) not in (int, float) or not math.isfinite(epoch):
        return None
    try:
        if sys.platform == "win32":
            return _win_clock()(epoch)
        t = time.localtime(epoch)
        return datetime.datetime(t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, min(t.tm_sec, 59))
    except (OverflowError, OSError, ValueError, TypeError):
        return None


def _day(moment):
    return datetime.date(moment.year, moment.month, moment.day)


def local_date(epoch):
    """Calendar day in the same zone as the displayed clock, or None for invalid timestamps."""
    moment = _local(epoch)
    return _day(moment) if moment is not None else None


def _clock(moment):
    return "%02d:%02d" % (moment.hour, moment.minute)


def _date(moment):
    return iface_(MONTHS[moment.month - 1], day=str(moment.day), year=str(moment.year))


def format_date(epoch):
    moment = _local(epoch)
    if moment is None:
        return ""
    return _date(moment)


def format_day(year, month, day):
    """A calendar day with no clock (a date a person typed, a sky's date): "" for a month outside 1-12."""
    if not 1 <= month <= 12:
        return ""
    return iface_(MONTHS[month - 1], day=str(day), year=str(year))


def format_time(epoch):
    moment = _local(epoch)
    return "" if moment is None else _clock(moment)


def _date_time(moment):
    return iface_(DATE_TIME, date=_date(moment), time=_clock(moment))


def format_date_time(epoch):
    moment = _local(epoch)
    return "" if moment is None else _date_time(moment)


def format_clock(epoch, now=None):
    """The time alone when ``epoch`` is today, else the date and the time; "" when the platform cannot convert it."""
    moment, today = _local(epoch), _local(time.time() if now is None else now)
    if moment is None or today is None:
        return ""
    return _clock(moment) if _day(moment) == _day(today) else _date_time(moment)


def format_when(epoch, now=None):
    """When something happened, always with its day: "Today 20:02", "Yesterday 15:46", "7 December 2026, 15:46".

    A chat list read after scrolling past group headings cannot rely on a bare clock time; same shape as
    ``format_clock`` otherwise, and "" when the timestamp cannot be converted.
    """
    moment, today = _local(epoch), _local(time.time() if now is None else now)
    if moment is None or today is None:
        return ""
    days = (_day(today) - _day(moment)).days
    if days == 0:
        return iface_(TODAY_AT, time=_clock(moment))
    if days == 1:
        return iface_(YESTERDAY_AT, time=_clock(moment))
    return _date_time(moment)



def message_time(row, now=None):
    """A recorded message time; there is deliberately no fallback to the conversation's activity time."""
    epoch = row.get("sent_at")
    return format_when(epoch, now) if type(epoch) in (int, float) and 0 < epoch else ""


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
