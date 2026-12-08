# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later

"""How brackets, numbers and signs between right-to-left and Latin text resolve (``rtl_text._classify``).

Two of the Unicode bidirectional algorithm's rules and the sign rule, each made symmetric so that ``rtl_text.to_logical`` reads a
visual line back to exactly the runs ``to_visual`` drew. No interface text of its own.
"""

import unicodedata

SIGNS = "+-−~±≈"   # A run of these that starts an operand is written onto it (``sign_start``).
_WORD_BOUNDARY = frozenset("()[]{}«»\"'“”‘’,;:.!?،؛؟")
_OPENING = {"(": ")", "[": "]", "{": "}", "«": "»", "`": "`"}   # A backtick closes the one before it.
_QUOTES = "'\""   # Straight quotes, the same mark at both ends ("'family-'": 2.2.0 review, d615f87b0be, MUST 3).
LITERAL_QUOTES = _QUOTES + "«`"


def _latin_alnum(ch):
    return ch.isascii() and ch.isalnum()


def _pair_brackets(text, classes, protected, literals=None):
    """A bracket pair takes the direction of what it encloses (the Unicode algorithm's N0, made symmetric).

    "ملف IES (Cycles)": without this the closing bracket sits between Latin and the line's end, takes the paragraph's
    direction and is drawn at the far left ("(IES (Cycles"). A pair enclosing right-to-left text is right to left; one
    enclosing only Latin is left to right when the nearest strong text on either side is Latin, and otherwise left to
    the neutral rules; either way what it encloses is one left-to-right unit. Both sides count (N0 asks only the side before) so that the visual line, read the other way by
    ``to_logical``, pairs the same way and gives back the same runs.
    """
    stack, pairs, count = [], [], len(text)
    for position, ch in enumerate(text):
        if classes[position] != "N" or position in protected:
            continue
        if ch in _QUOTES:   # A straight quote pairs only at a word's edge: "it's" and "5' tall" never open one.
            if stack and stack[-1][1] == ch and (position + 1 == count or not _latin_alnum(text[position + 1])):
                pairs.append((stack.pop()[0], position))
            elif position == 0 or not _latin_alnum(text[position - 1]):
                stack.append((position, ch))
            continue
        if stack and ch == stack[-1][1]:
            pairs.append((stack.pop()[0], position))
        elif ch in _OPENING:
            stack.append((position, _OPENING[ch]))
        elif ch in _OPENING.values() and any(item[1] == ch for item in stack):
            last = max(index for index, item in enumerate(stack) if item[1] == ch)
            if all(item[1] in _QUOTES for item in stack[last + 1:]):   # Quotes left open inside close with it.
                pairs.append((stack[last][0], position))
                del stack[last:]
            else:
                stack = [item for item in stack if item[1] != ch]

    def strong(start, step):
        index = start
        while 0 <= index < len(classes):
            if classes[index] in ("L", "R"):
                return classes[index]
            if classes[index] == "D":
                return "R"
            index += step
        return None

    for opening, closing in sorted(pairs, key=lambda pair: pair[1] - pair[0]):   # Inner pairs first.
        inside = set(classes[opening + 1:closing])
        if "R" in inside:
            direction = "R"
        elif "L" not in inside:
            continue
        else:
            if literals is not None and text[opening] in LITERAL_QUOTES:
                literals.append((opening, closing + 1))
            # Latin alone inside: one left-to-right unit, the neutrals at its edges with it ("(/v1/models)",
            # "«recovered-…»", "`angelo`"), as an isolate would lay it out; the pair itself stays on the
            # sentence's side unless Latin text is next to it.
            for index in range(opening + 1, closing):
                if classes[index] == "N" and index not in protected:
                    classes[index] = "L"
            if "L" not in (strong(opening - 1, -1), strong(closing + 1, 1)):
                continue
            direction = "L"
        classes[opening] = classes[closing] = direction


def _numbers_by_latin(classes):
    """A number next to Latin text (only neutrals between) belongs to it: "Angelo 1.1", "Blender 5.2".

    Otherwise a number is its own left-to-right run placed in right-to-left order, so numbers separated by
    " · " keep their places ("الأطر 1–240 · 1920×1080 · 128 عينةً"). The test looks both ways, unlike the
    Unicode algorithm's W7, so that reversing the runs gives back the same runs (``to_logical`` is exact).
    """
    count, following = len(classes), None
    right = [None] * count
    for index in range(count - 1, -1, -1):
        right[index] = following
        if classes[index] in ("L", "R"):
            following = classes[index]
    position, left = 0, None
    while position < count:
        if classes[position] != "D":
            if classes[position] in ("L", "R"):
                left = classes[position]
            position += 1
            continue
        end = position
        while end < count and classes[end] == "D":
            end += 1
        # Preserve the previous scan's propagation from already converted runs,
        # while finding the following strong direction once, not per number.
        if "L" in (left, right[end - 1]):
            classes[position:end] = ["L"] * (end - position)
            left = "L"
        position = end


def is_boundary(ch):
    """A word boundary around a signed operand: white space, a bracket, a quote or a punctuation mark. An ellipsis is
    not one ("recovered-…" is a word cut short, never a sign)."""
    return ch.isspace() or ch in _WORD_BOUNDARY


def sign_start(text, operand, end, neutral=None, inside=frozenset(), *, ellipsis_boundary=False):
    """Where the signs written onto the operand ``text[operand:end]`` begin, or ``operand`` when it has none.

    The one sign rule, for a Latin word ("+Z", "--offline-mode", ``_signs_by_latin``) and for a format field
    ("−{count}", ``rtl_text.bound_fields``) alike: a run of ``SIGNS`` directly before the operand, with a word boundary
    (or the line's start) before the run and one (or the line's end) after the operand. Visual order swaps a
    left-to-right run's neighbours and mirrors brackets, so the test holds the same on the visual form and
    ``to_logical`` reads it back. ``neutral(index)`` says a sign is still unresolved (``_classify``'s classes);
    a character at an index in ``inside`` belongs to another operand and is never a boundary (the "}" of "{a}-{b}").
    A brace field has an explicit edge, so its caller may also treat an ellipsis as a boundary.
    """
    start = operand
    while start and text[start - 1] in SIGNS and (neutral is None or neutral(start - 1)):
        start -= 1
    if start == operand:
        return operand
    for index in (start - 1, end):
        if 0 <= index < len(text):
            boundary = is_boundary(text[index]) or (ellipsis_boundary and text[index] == "…")
            if index in inside or not boundary:
                return operand
    return start


def _signs_by_latin(text, classes):
    """Signs that start a Latin word belong to it (``sign_start``): "+Z", "-Y", "--offline-mode", "(-tc)".

    Resolved by a right-to-left paragraph, such a sign would land after its operand ("Z+"), which the number rule
    keeps from happening to a "+" before a digit.
    """
    count = len(text)
    for position in range(1, count):
        if not (text[position - 1] in SIGNS and classes[position - 1] == "N" and classes[position] == "L"
                and unicodedata.bidirectional(text[position]) == "L"):
            continue
        word = position
        while word < count and (classes[word] in ("L", "D") or (
                not is_boundary(text[word]) and word + 1 < count and classes[word + 1] in ("L", "D")
                and classes[word - 1] in ("L", "D"))):
            word += 1   # Letters, digits and the joiners between them ("offline-mode", "v2.1").
        start = sign_start(text, position, word, lambda index: classes[index] == "N")
        classes[start:position] = ["L"] * (position - start)
