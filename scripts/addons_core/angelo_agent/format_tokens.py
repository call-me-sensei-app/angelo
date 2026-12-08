# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The format fields of a message, found once by their own grammar: Python's ``str.format`` fields and C's printf
directives.

``rtl_text`` lays each field out as one left-to-right unit and anchors nothing inside one; the catalogue validator
compares them byte for byte and printf arguments by position and type. One tokenizer for both, so a field the layout
keeps whole is the field the validator checks (2.2.0 review: "{value: #x}" was anchored inside its spec, "%u" and
"%(name2)s" were outside both regular expressions, and "{value:{width}}" was seen as "{width}").

* A brace field is ``{`` name [``!`` conversion] [``:`` spec] ``}``, with an empty, positional or named argument and
  optional attribute or index access. The spec holds at most one level of nested
  fields ("{value:{width}.{precision}f}"); "{{" and "}}" are literal braces. Braced text with a right-to-left letter is
  prose, not a field.
* A printf directive is ``%`` [argument ``$``] [``(``name``)``] flags width [``.`` precision] [length] conversion,
  and ``%%``; ``%r`` is Python's (Blender's own scripts format with it: the SVG importer). The space flag needs
  an explicit argument number here: "50% done" is a percentage and a word.

No ``bpy``.
"""

import re

_RTL = re.compile("[֐-ࣿיִ-ﻼ]")
PRINTF = re.compile(r"%(?:(?P<arg>0*[1-9][0-9]*)\$)?(?:\((?P<name>[A-Za-z_][A-Za-z_0-9]*)\))?"
                    r"(?P<flags>(?(arg)[-+ #0]*|[-+#0]*))(?P<width>\d+|\*)?"
                    r"(?:\.(?P<precision>\d*|\*))?(?P<length>hh|h|ll|l|z|j|t|L|q)?"
                    r"(?P<conversion>[diouxXeEfFgGaAcspr])|%%")
_BRACE_HEAD = re.compile(r"\{(?:[^\W\d]\w*|\d+)?(?:\.[^\W\d]\w*|\[[^\[\]{}\n]+\])*(?:![ars])?(?=[:}])")
# What one argument is read as (the C variadic type): two directives agree when they read the same type.
_INTEGER = {"": "int", "hh": "int", "h": "int", "l": "long", "ll": "long long", "q": "long long", "z": "size_t",
            "j": "intmax_t", "t": "ptrdiff_t", "L": "long long"}


def spans(text):
    """``(start, end, kind)`` for each field of ``text`` in order, ``kind`` "brace", "printf" or "percent" (``%%``)."""
    found, position, count = [], 0, len(text)
    while position < count:
        ch = text[position]
        if ch == "{":
            if text.startswith("{{", position):
                position += 2
                continue
            end = _brace_end(text, position)
            if end:
                found.append((position, end, "brace"))
                position = end
                continue
        elif ch == "}" and text.startswith("}}", position):
            position += 2
            continue
        elif ch == "%":
            match = PRINTF.match(text, position)
            if match:
                found.append((position, match.end(), "percent" if match.group(0) == "%%" else "printf"))
                position = match.end()
                continue
        position += 1
    return found


def _brace_end(text, start):
    """The end of the brace field starting at ``start``, or 0 when it is not one (unclosed, too deep, prose)."""
    depth, position = 0, start
    while position < len(text):
        ch = text[position]
        if ch == "{":
            head = _BRACE_HEAD.match(text, position)
            if not head:
                return 0
            depth += 1
            if depth > 2:
                return 0
            position = head.end()
            continue
        elif ch == "}":
            depth -= 1
            if not depth:
                body = text[start:position + 1]
                return 0 if _RTL.search(body) or "\n" in body else position + 1
        position += 1
    return 0


def tokens(text):
    """The text of each field of ``text`` in order ("{count:,}", "%.2f", "%%")."""
    return [text[start:end] for start, end, _ in spans(text)]


def printf_arguments(text):
    """The C type each printf argument is read as, by argument number: ``["int", "double"]``. ``None`` when the
    directives mix numbered and unnumbered forms, skip a number, or read one argument as two types (undefined
    behaviour in C), and an empty list for a message without printf directives. ``*`` widths are arguments too."""
    numbered, plain = {}, []
    for start, end, kind in spans(text):
        if kind != "printf":
            continue
        match = PRINTF.match(text, start)
        if match.group("name"):
            continue   # Python's "%(name)s": read by name, in any order.
        reads = [("int", None) for part in ("width", "precision") if match.group(part) == "*"]
        reads.append((_type(match), match.group("arg")))
        for kind_read, argument in reads:
            if match.group("arg"):
                if any(match.group(part) == "*" for part in ("width", "precision")):
                    return None   # "%1$*d" mixes a numbered value with an unnumbered width.
                index = int(argument or match.group("arg"))
                if numbered.get(index, kind_read) != kind_read:
                    return None
                numbered[index] = kind_read
            else:
                plain.append(kind_read)
    if numbered and plain:
        return None
    if numbered:
        if sorted(numbered) != list(range(1, len(numbered) + 1)):
            return None
        return [numbered[index] for index in sorted(numbered)]
    return plain


def _type(match):
    conversion, length = match.group("conversion"), match.group("length") or ""
    if conversion in "diouxXc":
        return ("u" if conversion in "ouxX" else "") + _INTEGER.get(length, "int")
    if conversion in "eEfFgGaA":
        return "long double" if length == "L" else "double"
    return "char *" if conversion == "s" else "object" if conversion == "r" else "void *"


def number(text, positions):
    """``text`` with its printf directives numbered: the k-th (0-based) gets argument ``positions[k]`` ("%d" with 2
    becomes "%2$d"); a directive already numbered is renumbered, and ``None`` drops its number."""
    out, last, index = [], 0, 0
    for start, end, kind in spans(text):
        if kind != "printf" or PRINTF.match(text, start).group("name"):
            continue
        match = PRINTF.match(text, start)
        body = text[start + 1 + (len(match.group("arg")) + 1 if match.group("arg") else 0):end]
        out.append(text[last:start] + ("%" if positions[index] is None else f"%{positions[index]}$") + body)
        last, index = end, index + 1
    out.append(text[last:])
    return "".join(out)


def printf_order(text):
    """The argument each printf directive of ``text`` reads, in the order they appear (1-based): "%d %d" gives
    [1, 2], "%2$d %1$d" [2, 1]. Python's named "%(name)s" directives are not counted."""
    order, plain = [], 0
    for start, end, kind in spans(text):
        if kind != "printf":
            continue
        match = PRINTF.match(text, start)
        if match.group("name"):
            continue
        if match.group("arg"):
            order.append(int(match.group("arg")))
        else:
            plain += 1
            order.append(plain)
    return order


_BRACE_ARG = re.compile(r"\{([^.\[!:}]*)")   # A brace field's argument: "" (automatic), a number or a name.


def _positional(text, start, end):
    """The argument of the brace field ``text[start:end]``: an int, "" (automatic), or None for a named field. Raises
    ValueError when its spec nests a positional field ("{:{}}"), whose reading order this module doesn't model."""
    head = _BRACE_HEAD.match(text, start)
    spec = text[head.end() + 1:end - 1] if text[head.end()] == ":" else ""
    for nested in re.finditer(r"\{", spec):
        argument = _BRACE_ARG.match(spec, nested.start()).group(1)
        if argument == "" or argument.isdigit():
            raise ValueError("nested positional field")
    name = _BRACE_ARG.match(text, start).group(1)
    return None if name and not name.isdigit() else (int(name) if name else "")


def brace_order(text):
    """The argument each positional brace field of ``text`` reads, in the order they appear (0-based): "{} {:s}"
    gives [0, 1], "{1} {0}" [1, 0]. Named fields ("{count}") are left out. ``None`` when automatic and numbered
    fields mix, or a spec nests a positional field: ``str.format`` and fmt refuse the first, and the second's
    reading order isn't modelled."""
    order, automatic, numbered = [], 0, False
    for start, end, kind in spans(text):
        if kind != "brace":
            continue
        try:
            argument = _positional(text, start, end)
        except ValueError:
            return None
        if argument == "":
            order.append(automatic)
            automatic += 1
        elif argument is not None:
            order.append(argument)
            numbered = True
    return None if automatic and numbered else order


def number_braces(text, positions):
    """``text`` with its positional brace fields numbered: the k-th (0-based) reads argument ``positions[k]``
    ("{:s}" with 1 becomes "{1:s}"); ``None`` makes it automatic again ("{1:s}" -> "{:s}"). Named fields stay."""
    out, last, index = [], 0, 0
    for start, end, kind in spans(text):
        if kind != "brace" or _positional(text, start, end) is None:
            continue
        name_end = _BRACE_ARG.match(text, start).end()
        number = "" if positions[index] is None else str(positions[index])
        out.append(text[last:start] + "{" + number)
        last, index = name_end, index + 1
    out.append(text[last:])
    return "".join(out)
