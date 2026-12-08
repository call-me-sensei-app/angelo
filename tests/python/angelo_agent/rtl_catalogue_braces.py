# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where each brace field of Blender's own visual-order catalogues (``locale/po``: ar, fa, he, ur) fills.

Blender builds these with fribidi (``_bl_i18n_utils.utils_rtl.log2vis``: paragraph direction from the first strong
character, each format field wrapped LRE..PDF) and ships the visual line, which ``str.format`` and fmt fill left to
right: two automatic fields can land swapped (2.3.0: 18 Urdu entries, "copied attributes from {} to {}" among them).
``placement(visual)`` recovers the reading-order line (candidates read back from the stored one, each kept only if
log2vis turns it into the stored line exactly), tags its fields with their reading-order index and lays it out again:
the tags at the stored positions say where each reading-order field is stored. That is the argument only while the
translation keeps the English order of its fields; where its word order differs (an Urdu sentence putting the object
before the slot), the argument is read from each field's role at the caller, and the test pins it (``ROLE_ORDERS``).
None when no candidate reproduces the stored line.
Needs the fribidi library (``FRIBIDI``); ``fields_problem`` needs nothing.
"""

import ctypes.util
import re
import string
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
for folder in ("scripts/modules", "scripts/addons_core", "scripts/angelo"):
    if str(ROOT / folder) not in sys.path:
        sys.path.insert(0, str(ROOT / folder))
from angelo_agent import format_tokens, rtl_text  # noqa: E402

CODES = ("ar", "fa", "he", "ur")   # Blender's right-to-left catalogues, stored in visual order.
FRIBIDI = ctypes.util.find_library("fribidi")
MARKS = re.compile("[‪-‮⁦-⁩]")
RTL = re.compile("[֐-ࣿיִ-﷿ﹰ-ﻼ]")
RUN = re.compile("%s(?:[ .,:;!?()'\"-]*%s)*" % (RTL.pattern, RTL.pattern))


def automatic(msgid):
    """Two or more automatic positional fields: the ones the visual order can swap."""
    order = format_tokens.brace_order(msgid)
    return order is not None and len(order) >= 2 and format_tokens.number_braces(msgid, [None] * len(order)) == msgid


def arguments(text):
    """``text``'s brace fields as ``str.format`` reads the whole template: a sorted list of ``(argument, conversion,
    spec)``, automatic fields numbered as the formatter fills them. Raises ValueError for a template the formatter
    refuses (a stray brace, a reversed ``{r!}``) or one that mixes automatic and numbered fields."""
    out, automatic, numbered = [], 0, False
    for _literal, name, spec, conversion in string.Formatter().parse(text):
        if name is None:
            continue
        head = re.split(r"[.\[]", name)[0]
        if head == "":
            name, automatic = str(automatic) + name, automatic + 1
        else:
            numbered = numbered or head.isdigit()
        out.append((name, conversion or "", spec or ""))
    if automatic and numbered:
        raise ValueError("automatic and numbered fields mixed")
    return sorted(out)


def fields_problem(msgid, msgstr):
    """Why ``msgstr``'s brace fields can't format ``msgid``'s arguments, or None: the whole template parses, numbered
    fields read each argument once, and each argument is read with the source's conversion and spec ("{1:s} {0:d}"
    for "{:s} {:d}" reads the string as an integer)."""
    try:
        wanted = arguments(msgid)
    except ValueError:
        return None   # Not a str.format template: nothing to compare.
    try:
        found = arguments(msgstr)
    except ValueError as error:
        return "fields don't parse (%s; a reversed '{!r}' reads '{r!}')" % error
    order = format_tokens.brace_order(msgstr) or []
    if format_tokens.number_braces(msgstr, [None] * len(order)) != msgstr and sorted(order) != list(range(len(order))):
        return "numbered fields don't read each argument once: %s" % order
    if wanted != found:
        return "fields differ by argument: %s vs %s" % (wanted, found)
    return None


def _log2vis(text):
    from _bl_i18n_utils import utils_rtl
    return next(utils_rtl.log2vis([text], SimpleNamespace(FRIBIDI_LIB=FRIBIDI)))


def _candidates(visual):
    seen = []
    for text in (rtl_text.to_logical(visual), rtl_text.to_logical(visual, isolates=True),
                 RUN.sub(lambda match: match.group(0)[::-1], visual), visual):
        text = MARKS.sub("", text)
        if text not in seen:
            seen.append(text)
    return seen


def placement(visual):
    """The reading-order index of the field at each stored position of ``visual``, or None (undetermined)."""
    count = len(format_tokens.brace_order(visual) or [])
    for source in _candidates(format_tokens.number_braces(visual, [None] * count)):
        try:
            if _log2vis(source) != format_tokens.number_braces(visual, [None] * count):
                continue
            tags = format_tokens.brace_order(_log2vis(format_tokens.number_braces(source, list(range(count)))))
        except Exception:  # noqa: BLE001 - an unreadable candidate is not the source.
            continue
        if tags is not None and sorted(tags) == list(range(count)):
            return tags
    return None
