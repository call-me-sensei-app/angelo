# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A conversation's automatic name: what the chat was asked for, cut to the width the chat list shows.

A chat with a name of its own keeps it (``conversation_title``: Rename). Without one, the chat is named by the first
request it worked on, never by the whole message: the first sentence of that request long enough to stand alone and
then its first such clause, at most ``BUDGET`` columns, with an ellipsis where the words had to be cut ("Build a stone
bridge across the river…"). A chat a connected app drives is named by the app's first task, not by the frame Angelo
puts around it (``external_transcript``), so sessions of one app in one file are told apart; a chat that has none yet
keeps the app's own line ("External: <app>"). A chat with nothing to name yet keeps ``sessions.UNTITLED`` ("New
chat").

Which row names it (``source_row``): the first one that states a task - the person's own request, a connected app's
task, or a worker chat's brief (written from its lead's plan). Angelo's own requests never do - a goal round, a
worker-done event, a continuation, an accepted preview, a plan card's Go (whose text is the model's plan, not the
person's words) - and neither does a steer.

The name is worked out again from that same row each time the chat list is written (``SessionCollection.update``):
shortening is deterministic, so a name never moves between saves, and no name is stored just to keep it. Standard
library only; no bpy.
"""

import unicodedata

from . import external_app_names, external_transcript, request_rows
from .conversation_title import clean_name

# A chat is named by a request from its start: the rows before it are Angelo's notices and the app's own line. A
# longer search would only read a conversation to find nothing.
ROWS = 64
# Columns a name may take: the Conversations popover's title column at its 13 px size. A wide (Chinese, Japanese,
# Korean, emoji) character takes two, so a name is at most this many characters and always under the chat list's
# own limit (``conversation_title.LIMIT``, 64).
BUDGET = 44
# Columns a clause must have to name the chat on its own. Below it the whole text is short enough to keep.
MINIMUM = 10
# Sentence ends a title stops at. A full stop counts only before a space or the end: never the point in "1.5".
SENTENCE_MARKS = "。！？!?；;\n"
# Clause ends, tried when the first sentence is too long. A comma counts only between words: never the one in "1,000".
CLAUSE_MARKS = "，,、；;"
# Brackets whose contents read as one phrase: a name never stops inside them ("按参考图（车不能压实线、车道要连续）").
OPENING = "（(【[「『《{"
CLOSING = "）)】]」』》}"
# What a paste may open with (a markdown heading, a list bullet, a quote) and what a name neither opens nor ends with.
MARKERS = " \t#>*-•·“”\"'`「」『』"
TRAILING = " \t。！？!?；;，,、:：.…-—~“”\"'`」』"
FENCE = "```"
ELLIPSIS = "…"


def name_of(row, budget=BUDGET):
    """The name ``row`` gives a chat (``shorten`` of its words, ``text_of``): "" when it names nothing. The line an
    app opens a chat with ("External: <app>") is a label, not a request: it is kept whole, not cut at its colon."""
    if isinstance(row, dict) and row.get("request_kind") == "external_session":
        label = external_app_names.conversation_title(row) or text_of(row)
        return _bounded(clean_name(label), budget)
    return shorten(text_of(row), budget)


def automatic_name(cache, state):
    """The name ``state``'s first request gives it, cached in ``cache`` per session id by row object identity so
    ``SessionCollection.note`` never re-shortens a pasted paragraph on every pump tick."""
    row = source_row(state.get("messages") or ())
    if row is None:
        return ""
    identity = state["id"]
    cached = cache.get(identity)
    if cached is not None and cached[0] is row:
        return cached[1]
    name = name_of(row)
    cache[identity] = (row, name)
    return name


def text_of(row):
    """The words ``row`` names a chat by: an app's message without Angelo's untrusted-input frame around it, the
    person's own words of a request (never the plan a plan card quotes for the model), or the row's text."""
    if not isinstance(row, dict):
        return ""
    text = row.get("text")
    if not isinstance(text, str):
        return ""
    kind = row.get("request_kind")
    if kind == "external_task":
        return external_transcript.unframed(text)
    if kind is None:
        return request_rows.persons_text(row) or ""
    return text


def source_row(rows):
    """The row that names the chat, or None when nothing does yet: the first task the chat worked on
    (``text_of`` says whose words those are and how they are read), else the line an app opened it with.

    A row that is not a request, a steer, and Angelo's own requests are never read (``request_rows``): a chat's name
    is what the person or their app asked for, not an event, a goal round or a held plan's Go."""
    if not isinstance(rows, (list, tuple)):
        return None
    opened = None
    for row in rows[:ROWS]:
        if not isinstance(row, dict) or row.get("role") != "user" or row.get("steer"):
            continue
        kind = row.get("request_kind")
        if kind == "external_session":
            opened = row if opened is None else opened   # The app's own line: only what its task falls back to.
            continue
        if kind in request_rows.HOST_REQUESTS and kind != request_rows.WORKER_BRIEF:
            continue
        if text_of(row).strip():
            return row
    return opened


def shorten(text, budget=BUDGET):
    """``text`` as a chat's name: its first line (a fenced block's content when it opens one) without the markdown,
    list or quote markers a paste opens with, then its first sentence long enough to stand alone (``MINIMUM``
    columns: "你好，请把…" is named by "请把…"), then its first such clause, tidied of the punctuation a name neither
    opens nor ends with, and cut to ``budget`` columns where it is still too long: at the space before its last word,
    or mid-word (every wide character is a word), with an ellipsis."""
    text = _opening(text)
    if not text:
        return ""
    text = _first_part(text, _sentences)
    text = _first_part(text, _clauses)
    text = _tidy(text)
    if not text:
        return ""
    return _bounded(text, budget)


def _first_part(text, split):
    """The first part of ``text`` ``split`` gives that is long enough to name a chat (``MINIMUM`` columns), else
    ``text`` itself: a greeting or a one-word remark before the request does not name it, and the request does."""
    return next((part for part in split(text) if _units(part.strip(MARKERS)) >= MINIMUM), text)


def _sentences(text):
    """``text`` split at its sentence ends (``_sentence_break``): "Make it blue. Then save." is two."""
    parts, start = [], 0
    while True:
        at = _sentence_break(text[start:])
        if at < 0:
            return parts + [text[start:]]
        parts.append(text[start:start + at])
        start += at + 1


def _clauses(text):
    """``text`` split at its clause ends (``_clause_break``): "你好，请把材质改成红色" is two."""
    parts, start = [], 0
    while True:
        at = _clause_break(text[start:])
        if at < 0:
            return parts + [text[start:]]
        parts.append(text[start:start + at])
        start += at + 1


def _opening(text):
    """The words a name is taken from: the first line that holds any, or the content of the fenced block that opens
    one, as one line without the marks a paste opens with and without control or layout characters."""
    if not isinstance(text, str):
        return ""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    index = 0
    if lines[0].lstrip().startswith(FENCE):   # A pasted code block names nothing by its fence: its content does.
        index = next((at for at in range(1, len(lines)) if not lines[at].lstrip().startswith(FENCE)), -1)
        if index < 0:
            return ""
    return _unmarked(clean_name(lines[index], limit=None))


def _unmarked(text):
    """``text`` without the markdown, list or quote markers it opens with (kept whole when that leaves nothing: a
    name is never empty for having been one marker)."""
    return text.lstrip(MARKERS) or text


def _sentence_break(text):
    """Where ``text``'s first sentence ends (``-1``: it holds none), never at the point of a decimal number and never
    inside brackets."""
    for index, character in _outside(text):
        if character in SENTENCE_MARKS:
            return index
        if character == "." and (index + 1 == len(text) or text[index + 1].isspace()):
            return index
    return -1


def _clause_break(text):
    """Where ``text``'s first clause ends (``-1``: it holds none), never at the comma of a number ("1,000") and never
    inside brackets."""
    for index, character in _outside(text):
        if character not in CLAUSE_MARKS:
            continue
        if character == "," and index + 1 < len(text) and text[index + 1].isdigit():
            continue
        return index
    return -1


def _outside(text):
    """``(index, character)`` for each character of ``text`` that is not inside brackets: the contents of a
    parenthetical read as one phrase, so a name never stops in the middle of one."""
    depth = 0
    for index, character in enumerate(text):
        if character in OPENING:
            depth += 1
        elif character in CLOSING:
            depth = max(0, depth - 1)
        elif depth == 0:
            yield index, character


def _cut(text, budget):
    """The longest start of ``text`` within ``budget`` columns: at the space before its last word when that keeps at
    least half the budget (a Latin name never stops inside a word), else at the character itself (every wide
    character is a word), and never right after a bracket that opens one."""
    width, end = 0, 0
    for index, character in enumerate(text):
        width += _width(character)
        if width > budget:
            break
        end = index + 1
    head = text[:end].rstrip()
    space = head.rfind(" ")
    if space > 0 and _units(head[:space]) >= budget // 2:
        head = head[:space].rstrip()
    return head.rstrip(OPENING)


def _bounded(text, budget):
    """``text`` cut to ``budget`` columns, with an ellipsis where it had to be cut."""
    if _units(text) <= budget:
        return text
    return _tidy(_cut(text, budget)) + ELLIPSIS


def _tidy(text):
    """``text`` as a name reads: runs of white space one space, none of the punctuation or quote a name neither opens
    nor ends with, and no markdown the request carried (``_plain``)."""
    return _plain(" ".join(text.split())).strip(MARKERS + TRAILING)


def _plain(text):
    """``text`` without the markdown a request may carry that a name never shows: a code span's ticks, and the
    asterisks of an emphasised span (a balanced pair; a stray one stays as typed, since it may be arithmetic)."""
    text = text.replace("`", "")
    return text.replace("**", "") if text.count("**") % 2 == 0 else text


def _units(text):
    """Columns ``text`` takes in the chat list (``_width``)."""
    return sum(_width(character) for character in text)


def _width(character):
    """The columns one character takes: two for a wide (Chinese, Japanese, Korean, emoji) one, one for a narrow one,
    and none for a combining mark, which draws on the character beside it."""
    if unicodedata.combining(character):
        return 0
    return 2 if unicodedata.east_asian_width(character) in "WF" else 1
