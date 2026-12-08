# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which tool a Gemini session's ACP permission request names (``own_request``), split from ``antigravity_boundary``
(which re-exports it): the CLI's own structured name, kind and call id decide; a title may only add refusals
(coordinator ruling (B), 2026-12-01: an honest Antigravity CLI, a hostile model). No bpy."""

HARMLESS_KINDS = frozenset({"think"})   # Thinking only: a mode switch is a change of the session's mode.
OWN_KINDS = frozenset({None, "other"})   # How an ACP agent reports an MCP tool; never read, edit, execute or fetch.

# How an ACP agent may spell a tool of the MCP server named ``server`` in a tool call's title (Zed's and Claude Code's
# conventions among them); the bare name too, every Angelo tool being ``angelo_*``.
_SPELLINGS = ("mcp__{s}__", "mcp_{s}_", "{s}__", "{s}/", "{s}.", "{s}:", "{s}_")


# How the Antigravity CLI names an MCP tool of the server ``server`` in its own structured fields: its tool name
# (``mcp_<server>_angelo_create_cube``, CLI 1.5.21), Claude Code's form, and its permission label (``<server>/<tool>``).
_REQUEST_SPELLINGS = ("mcp_{s}_", "mcp__{s}__", "{s}/")


def own_request(tool_call, names, server):
    """The Angelo tool a permission request's tool call names exactly, or None. It names one only when: ``kind`` is
    absent or ``"other"`` (an MCP tool's); ``toolCallId`` is a non-empty string with no surrounding space; ``status``
    is absent or a pending state; ``title`` and ``_meta`` are a string and an object when present; at least one of the
    CLI's own structured names is present (``name``; ``_meta``'s ``toolName``, ``tool_name``, ``name``), each exactly
    one of ``_REQUEST_SPELLINGS`` for ``server`` followed by one tool of ``names``, all naming the same tool (the live
    1.5.21 request: ``"name": "mcp_<server>_angelo_create_cube"``); and every identifier in the title names that same
    tool (``_title_names_only``). The title is display text (``"Run mcp_<server>_angelo_create_cube"``): alone it names
    nothing. Anything else, malformed included, is nobody's."""
    if not isinstance(tool_call, dict):
        return None
    if "sessionUpdate" in tool_call and tool_call["sessionUpdate"] not in ("tool_call", "tool_call_update"):
        return None   # Explicitly something other than a tool call.
    if "kind" in tool_call and tool_call["kind"] != "other":
        return None
    if "status" in tool_call and tool_call["status"] not in PENDING:
        return None
    identity = tool_call.get("toolCallId")
    if not isinstance(identity, str) or not identity or identity != identity.strip():
        return None
    if "title" in tool_call and not isinstance(tool_call["title"], str):
        return None
    if "_meta" in tool_call and not isinstance(tool_call["_meta"], dict):
        return None
    meta = tool_call.get("_meta", {})
    structured = [tool_call[key] for key in ("name",) if key in tool_call] + [
        meta[key] for key in ("toolName", "tool_name", "name") if key in meta]
    if not structured:
        return None
    resolved = {_exact(text, names, server) for text in structured}
    if len(resolved) != 1 or None in resolved:
        return None
    tool = next(iter(resolved))
    if "title" in tool_call and not _title_shows(tool_call["title"], tool, server):
        return None
    return tool


LATCHED = 64   # Distinct identity facts kept per call (kinds, names, title identifier sets); more contradicts.
IDENTIFIER_LIMIT, IDENTIFIERS = 512, 16   # A name or title identifier longer, or a title with more, is unreadable.
# Argument evidence retained (the latest ``rawInput`` and ``args`` of each call until it settles, or until its turn
# ends): each value within twice the tool server's largest request body (antigravity_mcp.BODY_LIMIT, 8 MiB: room for
# the CLI's own keys and re-rendered numbers); for all unsettled calls of a session, 64 MiB.
CALL_BYTES, SESSION_BYTES = 2 * 8 * 1024 * 1024, 64 * 1024 * 1024
PENDING = frozenset({"pending", "in_progress"})   # A call not yet run; completed and failed ones are never approved.
_PUNCTUATION = ".,;:!?()[]{}<>\"'`"


def _exact(text, names, server):
    """The tool of ``names`` that ``text`` spells exactly as ``_REQUEST_SPELLINGS`` for ``server`` (one match), else
    None."""
    if not isinstance(text, str):
        return None
    found = {text[len(p):] for p in (spelling.format(s=server) for spelling in _REQUEST_SPELLINGS)
             if text.startswith(p) and text[len(p):] in names}
    return next(iter(found)) if len(found) == 1 else None


def _identifiers(title):
    """The identifiers of display ``title`` (each word with ``_`` or ``/`` once surrounding punctuation is removed), a
    small set kept in place of the title itself; None when it isn't text or has more or longer identifiers than any
    tool title (``IDENTIFIERS``, ``IDENTIFIER_LIMIT``): unreadable."""
    if not isinstance(title, str):
        return None
    found = {word.strip(_PUNCTUATION) for word in title.split()}
    found = frozenset(word for word in found if "_" in word or "/" in word)
    if len(found) > IDENTIFIERS or any(len(word) > IDENTIFIER_LIMIT for word in found):
        return None
    return found


def _shows(identifiers, tool, server):
    """Whether a title with ``identifiers`` (``_identifiers``) shows ``tool``: every identifier is that tool or one of
    its spellings for ``server``, and at least one is, so a title of another action (``"browser"``) never passes."""
    if identifiers is None:
        return False
    own = {tool} | {spelling.format(s=server) + tool for spelling in _REQUEST_SPELLINGS}
    return bool(identifiers) and identifiers <= own


def _title_shows(title, tool, server):
    """Whether display ``title`` shows ``tool`` (``_shows`` of its ``_identifiers``)."""
    return _shows(_identifiers(title), tool, server)


def _title_names_only(title, tool, server):
    """Whether every identifier in display ``title`` (a word with ``_`` or ``/`` once surrounding punctuation is
    removed) is ``tool`` itself or one of its spellings for ``server``: any other identifier, of any server or of no
    known tool at all, could be a different tool."""
    if not isinstance(title, str):
        return False
    own = {tool} | {spelling.format(s=server) + tool for spelling in _REQUEST_SPELLINGS}
    for word in title.split():
        word = word.strip(_PUNCTUATION)
        if ("_" in word or "/" in word) and word not in own:
            return False
    return True


