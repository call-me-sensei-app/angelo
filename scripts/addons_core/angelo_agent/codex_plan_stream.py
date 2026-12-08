# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Streamed reply text of a Codex typed plan (split from ``codex_plan``, 500-line rule; ``codex_plan``
re-exports ``ReplyStream``)."""

import re

_REPLY_START = re.compile(r'\s*\{\s*"reply"\s*:\s*"')
_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


class ReplyStream:
    """The text a plan message shows as it streams.

    A JSON message streams only its reply (strict outputs keep the schema's
    key order, reply first); raw JSON never reaches the chat. A message that
    does not start with ``{`` is a plain answer and streams as it is.
    """

    def __init__(self):
        self.buffer, self.position, self.done, self.plain = "", None, False, False

    def feed(self, delta):
        if not isinstance(delta, str):
            return ""
        if self.plain:
            return delta
        if self.done:
            return ""
        self.buffer += delta
        if self.position is None:
            stripped = self.buffer.lstrip()
            if stripped and not stripped.startswith("{"):
                self.plain, self.done = True, True
                return self.buffer
            match = _REPLY_START.match(self.buffer)
            if match is None:
                compact = re.sub(r"\s+", "", self.buffer)
                self.done = not '{"reply":"'.startswith(compact)
                return ""
            self.position = match.end()
        text, index, buffer = [], self.position, self.buffer
        while index < len(buffer):
            character = buffer[index]
            if character == '"':
                self.done = True
                break
            if character != "\\":
                text.append(character)
                index += 1
                continue
            if index + 1 >= len(buffer):
                break
            escape = buffer[index + 1]
            if escape != "u":
                text.append(_ESCAPES.get(escape, escape))
                index += 2
                continue
            code, used = self._unicode(buffer, index)
            if used == 0:
                break
            text.append(code)
            index += used
        self.position = index
        return "".join(text)

    def _unicode(self, buffer, index):
        """``(text, characters used)`` for a ``\\uXXXX`` escape (and its low surrogate), or ``("", 0)`` to wait."""
        if index + 6 > len(buffer):
            return "", 0
        try:
            code = int(buffer[index + 2:index + 6], 16)
        except ValueError:
            self.done = True
            return "", 0
        if not 0xD800 <= code < 0xDC00:
            return chr(code), 6
        if index + 12 > len(buffer):
            return "", 0
        try:
            low = int(buffer[index + 8:index + 12], 16) if buffer[index + 6:index + 8] == "\\u" else -1
        except ValueError:
            low = -1
        if 0xDC00 <= low < 0xE000:
            return chr(0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)), 12
        return "�", 6
