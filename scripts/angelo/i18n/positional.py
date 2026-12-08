# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a translation may number its printf directives ("%2$d"), and the exact grammar it may use there.

Numbering exists for one reason: Arabic is stored in visual order, where a sentence's directives stand last-first,
so its build numbers them (``catalogs.visual_text``). Only ``BLI_vsnprintf_positional`` reads them on every
platform; the C library does not on Windows, Python's ``%`` never. So a numbered directive is accepted only

* in Arabic (another language reorders its words, never its arguments: it is stored in reading order),
* in an entry whose consumer was traced to that formatter (``positional_consumers.json``: the message, its source
  file and the call that formats it; ``test_native_rtl_printf`` checks the call still stands there), and
* written in the formatter's own grammar (``NATIVE``), every ``%`` of the message, so a translation the formatter
  would refuse (and show unformatted) never ships: "%1$d … % d" mixes in a directive it cannot number.

The grammar is the subset the shipped entries need (2.2.0 review: "%zd", "%ju" and "%ls" were read as other types):
``%n$`` (1 to 32) then flags ``-+ #0``, a width, a precision, and one of ``d i`` (int), ``s`` (string), ``f F e E g G``
(double); and ``%%``. ``BLI_string_positional.hh`` documents the same subset.
"""

import json
import re
from pathlib import Path

CONSUMERS = Path(__file__).with_name("positional_consumers.json")
MAX_ARGUMENT = 32
MAX_DIRECTIVES = 64
NATIVE = re.compile(r"%(?:%|(?:(?P<arg>[0-9]+)\$)?(?P<spec>[-+ #0]*(?:[1-9][0-9]*)?(?:\.[0-9]*)?"
                    r"(?P<conversion>[disfFeEgG])))")
_NUMBERED = re.compile(r"%%|%[0-9]+\$")


def numbered(text):
    """True when ``text`` has a numbered printf directive ("%2$s")."""
    return any(match[0] != "%%" for match in _NUMBERED.finditer(text))


def consumers():
    """The audited ``(context, msgid)`` keys, by catalogue ("angelo" or "blender")."""
    found = {}
    for item in json.loads(CONSUMERS.read_text(encoding="utf-8")):
        found.setdefault(item["catalogue"], set()).add((item["context"], item["msgid"]))
    return found


def _read(text, *, numbered_format):
    """The native argument types and (argument, spec) tokens, including literal percents at position zero."""
    position, types, tokens = 0, {}, []
    while (position := text.find("%", position)) != -1:
        match = NATIVE.match(text, position)
        conversion = match["conversion"] if match else None
        if not match or (conversion and (match["arg"] is not None) != numbered_format):
            raise ValueError(f"'{text[position:position + 6]}' is outside the native printf grammar")
        if numbered_format and len(tokens) == MAX_DIRECTIVES:
            raise ValueError(f"more than {MAX_DIRECTIVES} directives, including %%")
        if conversion:
            if numbered_format:
                digits = match["arg"].lstrip("0")
                if not digits or len(digits) > len(str(MAX_ARGUMENT)) or int(digits) > MAX_ARGUMENT:
                    raise ValueError(f"argument {match['arg']} is outside 1 to {MAX_ARGUMENT}")
                argument = int(digits)
            else:
                argument = len(types) + 1
            kind = "int" if conversion in "di" else "const char *" if conversion == "s" else "double"
            if types.setdefault(argument, kind) != kind:
                raise ValueError(f"argument {argument} is read as two types")
            tokens.append((argument, "%" + match["spec"]))
        else:
            tokens.append((0, "%%"))
        position = match.end()
    arguments = sorted(types)
    if arguments != list(range(1, len(types) + 1)):
        raise ValueError("numbered printf arguments skip a number")
    return [types[index] for index in arguments], sorted(tokens)


def grammar_problem(text):
    """Why the native formatter would refuse the numbered ``text`` (and show it unformatted), or None."""
    try:
        _read(text, numbered_format=True)
    except ValueError as error:
        return str(error)
    return None


def problem(english, code, key, text, catalogue="angelo"):
    """Check a numbered translation against its audited consumer, native grammar and English format."""
    if code != "ar":
        return "numbered printf directives are for Arabic's visual order only"
    if key not in consumers().get(catalogue, set()):
        return ("numbered printf directives in a message whose formatter was not traced: add it to "
                "positional_consumers.json once its call is shown to format through BLI_vsnprintf_positional")
    try:
        read, tokens = _read(text, numbered_format=True)
        wanted, source_tokens = _read(english, numbered_format=False)
    except ValueError as error:
        return str(error)
    if wanted != read:
        return f"printf arguments differ by position or type: {wanted} vs {read}"
    if source_tokens != tokens:
        return f"printf directives differ by argument or format: {source_tokens} vs {tokens}"
    return None
