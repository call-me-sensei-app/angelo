# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""FBX header classification and file-reference tokens, following the bundled ufbx parser."""

import re
from typing import NamedTuple

HEADER_BYTES = 64 * 1024
BINARY_MAGIC = b'Kaydara FBX Binary  \x00\x1a'
BINARY_HEADER_SIZE = 27
UTF8_SIGNATURE = b'\xef\xbb\xbf'
_MAX_ASCII_DEPTH = 32  # ufbx's UFBXI_MAX_NODE_DEPTH.

# ufbxi_read_texture() and ufbxi_read_video() recognize both spellings of each field.
MEDIA_NODES = frozenset({b'Texture', b'Video'})
PATH_FIELDS = frozenset({b'FileName', b'Filename', b'RelativeFileName', b'RelativeFilename'})
PROPERTY_VALUE_START = {b'Properties60': 3, b'Properties70': 4}

_FIRST_VERSION = re.compile(rb'^[ \t\r\n]*;[ \t]*FBX[ \t]*([0-9])\.([0-9])\.([0-9])')
_PROJECT_COMMENT = re.compile(rb'[ \t\r]*;[ \t]*FBX[ \t]*[0-9]+\.[0-9]+\.[0-9]+[ \t]*project[ \t]+file[ \t\r]*$')
_TRIVIA = re.compile(rb'(?:[ \t\r\n]+|;[^\n\x00]*)*')
_WORD = rb'[A-Za-z_][A-Za-z0-9_()\-]*'
_STRING = rb'"[^"\x00]*"'
_TOKEN = re.compile(rb';[^\n\x00]*|' + _STRING + rb'|(?P<word>' + _WORD + rb')|(?P<mark>[{}"\x00])')
_VALUE = re.compile(_STRING + rb'|' + _WORD + rb'|[0-9+.\-][0-9+.eE+\-]*[A-Za-z0-9#()]*')
_ESCAPES = {b'&quot;': b'"', b'&cr;': b'\r', b'&lf;': b'\n'}
_ESCAPE = re.compile(rb'&(?:quot|cr|lf);')


class Header(NamedTuple):
    kind: str | None
    version: int | None = None
    endian: str | None = None


def classify_header(head):
    """Recognize a binary header or the ASCII version comment/header node in the shared prefix."""
    if head.startswith(BINARY_MAGIC):
        if len(head) < BINARY_HEADER_SIZE:
            return Header(None)
        big_endian = bool(head[22])
        return Header('binary', int.from_bytes(head[23:27], 'big' if big_endian else 'little'),
                      '>' if big_endian else '<')
    head = head[:HEADER_BYTES].removeprefix(UTF8_SIGNATURE)
    if b'FBX' not in head and b'Objects' not in head:
        return Header(None)
    if match := _FIRST_VERSION.match(head):
        version = int(b''.join(match.groups())) * 10
        if version:
            return Header('ascii', version)
    depth = 0
    for token in _TOKEN.finditer(head):
        mark = token.group('mark')
        if mark in (b'"', b'\x00'):
            break
        if mark == b'{':
            depth += 1
        elif mark == b'}':
            depth -= 1
        word = token.group('word')
        if depth == 0 and word in (b'FBXHeaderExtension', b'Objects'):
            colon = _after_trivia(head, token.end())
            if head[colon:colon + 1] == b':':
                if word == b'FBXHeaderExtension' or head[_after_trivia(head, colon + 1):].startswith(b'{'):
                    return Header('ascii')
        if token[0].startswith(b';') and _PROJECT_COMMENT.fullmatch(token[0]):
            return Header('ascii')
    return Header(None)


def read_header(handle):
    head = handle.read(BINARY_HEADER_SIZE)
    if not head.startswith(BINARY_MAGIC):
        head += handle.read(HEADER_BYTES - len(head))
    return classify_header(head)


def shader_filename(key):
    """The inputs used by ufbxi_finalize_shader_texture() for file-backed shaders."""
    return key.rsplit(b'|', 1)[-1] in {b'Filename', b'filename'}


def _after_trivia(text, offset):
    return _TRIVIA.match(text, offset).end()


def _node_values(text, offset, limit):
    """Read a bounded prefix of a node's values. Unknown value layouts are refused."""
    offset = _after_trivia(text, offset)
    # ufbxi_ascii_parse_node() accepts a leading comma before the first value.
    if text[offset:offset + 1] == b',':
        offset = _after_trivia(text, offset + 1)
    for _index in range(limit):
        if text[offset:offset + 1] in (b'*', b'\x00'):
            raise ValueError
        match = _VALUE.match(text, offset)
        if match is None:
            return
        offset = _after_trivia(text, match.end())
        if text[offset:offset + 1] == b':' and re.fullmatch(_WORD, match[0]):
            # A following node's name can follow an empty filename field.
            return
        value = match[0]
        yield _ESCAPE.sub(lambda escape: _ESCAPES[escape[0]], value[1:-1]) if value.startswith(b'"') else None
        if text[offset:offset + 1] != b',':
            return
        offset = _after_trivia(text, offset + 1)


def ascii_paths(text):
    """Yield explicit texture paths. The native ASCII importer uses media names as labels."""
    pending_key = None
    blocks = []
    for token in _TOKEN.finditer(text):
        mark = token.group('mark')
        if mark in (b'"', b'\x00'):
            raise ValueError
        if mark == b'{':
            if len(blocks) >= _MAX_ASCII_DEPTH:
                raise ValueError
            blocks.append(pending_key)
            pending_key = None
            continue
        if mark == b'}':
            if blocks:
                blocks.pop()
            pending_key = None
            continue
        key = token.group('word')
        if key is None:
            continue
        colon = _after_trivia(text, token.end())
        if text[colon:colon + 1] != b':':
            continue

        pending_key = key
        if key in PATH_FIELDS:
            if (path := next(_node_values(text, colon + 1, 1), None)) is not None:
                yield path
        if blocks and (start := PROPERTY_VALUE_START.get(blocks[-1])):
            values = _node_values(text, colon + 1, 6)
            name = next(values, None)
            if name is not None and shader_filename(name):
                for index, value in enumerate(values, 1):
                    if index >= start and value is not None:
                        yield value
