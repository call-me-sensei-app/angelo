# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The boundary of one Antigravity ACP session: which tool calls are Angelo's, and the watch on its settings.

Contract: doc/angelo/ai_providers.rst, "Gemini subscription". Split from ``antigravity_session`` (which re-exports
``Boundary`` and ``own_tool``), which holds the handshake, sign-in and configuration it is used with. No bpy.

* **The boundary** (``Boundary``): Angelo grants nothing native through ACP's permission requests. A request is
  allowed once (``allow_once``, never ``allow_always``) only when its tool call is exactly one of the tools this
  session listed on Angelo's own server (``own_request``: an MCP kind, a call id, and the CLI's structured names, every
  one spelled with the server and agreeing, with a title that names no other tool); every other request, ambiguous,
  missing or naming two tools, is rejected. Antigravity
  CLI 1.5.21 asks before running an MCP tool its own safety check can't classify, Angelo's allow rule
  (``antigravity_cli.settings``) notwithstanding; the call then still meets Angelo's own approval when it reaches
  ``Controller.request_tool``. A tool call the agent reports as completed is
  Angelo's only when it names one of Angelo's tools, is not a native kind, and matches a call Angelo's tool server
  admitted in this turn (``served``, once per admitted call); any other completed tool (other than thinking) is a
  boundary violation: the turn ends and the process is ended. A call keeps its state after it completes: a later report
  that names another tool or a native kind is a violation too. The titles are the agent's text, so a title alone never
  makes a call Angelo's, and a title and a tool name that disagree make it nobody's.
"""

import copy
import threading

from .antigravity_identity import HARMLESS_KINDS, OWN_KINDS, _SPELLINGS  # noqa: E402,F401  (their home)

def _angelo_name(candidate, names, prefixes):
    text = candidate.strip()
    if text in names:
        return text
    return next((text[len(p):] for p in prefixes if text.startswith(p) and text[len(p):] in names), None)


def own_tool(tool_call, names, server):
    """The Angelo tool a tool call names (one of ``names``), when its kind could be an MCP tool's; else None. Every
    tool name it carries (``_meta``) must name that same Angelo tool, and a title that names an Angelo tool must agree:
    a report that names two tools, or an Angelo tool and another, is nobody's."""
    if not isinstance(tool_call, dict) or tool_call.get("kind") not in OWN_KINDS:
        return None
    meta = tool_call.get("_meta") if isinstance(tool_call.get("_meta"), dict) else {}
    prefixes = [spelling.format(s=server) for spelling in _SPELLINGS]
    tool_names = [meta.get(key) for key in ("toolName", "tool_name", "name") if isinstance(meta.get(key), str)]
    if isinstance(tool_call.get("name"), str):   # The CLI's structured tool name (1.5.21: mcp_<server>_<tool>).
        tool_names.append(tool_call["name"])
    if not tool_names:   # Only the CLI's structured names make a call Angelo's; a title may only refuse (ruling B).
        return None
    resolved = {_angelo_name(candidate, names, prefixes) for candidate in tool_names}
    if len(resolved) != 1 or None in resolved:
        return None   # A tool name that is not Angelo's, or two different ones.
    title = tool_call.get("title")
    from_title = _angelo_name(title, names, prefixes) if isinstance(title, str) else None
    name = next(iter(resolved))
    return name if from_title in (None, name) else None


from .antigravity_identity import (CALL_BYTES, IDENTIFIER_LIMIT, LATCHED, PENDING, SESSION_BYTES,  # noqa: F401,E402
                                   _REQUEST_SPELLINGS, _exact, _identifiers, _shows, _title_names_only, _title_shows,
                                   own_request)


class Boundary:
    """One session's watch on the agent's tools and settings (module docstring). Thread-safe. Made as soon as the
    session exists, with nothing ``wanted`` yet; ``settle`` gives it the configured values once they are set."""

    def __init__(self, names, server, wanted=None, *, on_violation, declared=None):
        self.names, self.server = frozenset(names), server
        # Tool name -> the argument names its input schema declares (None: unknown, every argument compared): what a
        # report's ``rawInput`` is matched on. A CLI may add keys of its own (agy 1.5.21: ``toolSummary``) that it
        # never sends to Angelo's server; they can't change what Angelo ran.
        self._declared = declared or (lambda name: None)
        self.wanted = {key: {value} for key, value in (wanted or {}).items()}   # Option id -> values it may hold now.
        self._on_violation = on_violation
        self._lock = threading.Lock()
        self._served = {}      # Angelo tool name -> this turn's admitted calls' arguments not yet matched.
        self._turn = 0         # Which turn is current (``new_turn``): a call belongs to the turn it was first seen in.
        self._calls = {}       # Tool call id -> what its reports said: title, kind, _meta, rawInput, status, turn, ...
        self._latest = None    # Option id -> value, as the server's last full option list reported them.
        self._categories = {}  # Option id -> its category in that list (model, mode, thought_level, ...).
        self._settled = None   # Once configuration is settled: whether the person chose a level (``settle``).
        self.denied = []       # (title, kind, toolCallId, turn) of each permission request Angelo rejected.
        self.allowed = []      # (Angelo tool, toolCallId, turn) of each request allowed once (``own_request``).
        self.allowed_options = set()   # Option ids it answered with an approval (rechecked as they are written).
        self._retained = 0     # Bytes of report text retained for this session (``_retain_locked``).
        self.violation = None  # Why the turn ended, once something not Angelo's ran.
        self._broken = False   # A failed check, latched under the lock the moment it is found (``holds``).

    def served(self, name, arguments=None):
        """Angelo's tool server admitted a call of ``name`` with ``arguments`` in this turn (once per call:
        ``antigravity_provider``)."""
        with self._lock:
            self._served.setdefault(name, []).append(copy.deepcopy(arguments or {}))   # A copy, as received.

    def new_turn(self):
        """A turn begins: no earlier turn's admitted calls, and no call first reported in an earlier turn, count."""
        with self._lock:
            self._served.clear()
            self._turn += 1
            for known in self._calls.values():   # An earlier turn's call is never credited: its evidence goes.
                if known.get("turn", self._turn) < self._turn:
                    self._settle_locked(known)

    def settle(self, wanted, chosen=False):
        """Configuration is done: the options must hold ``wanted`` from now; False when the server's latest full list
        says otherwise: another value (an update between the setter's answer and now included), a model option not
        configured, a mode option not configured holding anything but the default, or (``chosen``: the person chose
        a level) a thinking-level option not configured."""
        with self._lock:
            self.wanted = {key: {value} for key, value in wanted.items()}
            self._settled = bool(chosen)
            return self._kept_locked()

    def holds(self):
        """Nothing this boundary checked has failed, even one whose violation is still being reported: publication
        and each prompt's admission ask this."""
        with self._lock:
            return not self._broken and self.violation is None

    def admit(self, step):
        """Run ``step`` (a session's publication, a prompt's queueing) only while nothing this boundary checked has
        failed, under the lock every check latches its failure under: a failure is either seen first, and ``step``
        refused (False), or found after ``step`` ran."""
        with self._lock:
            if self._broken or self.violation is not None:
                return False
            step()
            return True

    def choose(self, chosen):
        """The person's level choice for this request (it can change between requests without any write); a list
        already reported is judged again with it. Whether it still holds."""
        with self._lock:
            if self._settled is not None:
                self._settled = bool(chosen)
                self._broken = self._broken or not self._kept_locked()
            return not self._broken and self.violation is None

    def expect(self, option_id, values):
        """``option_id`` may hold any of ``values`` from now (a change Angelo itself is making); the latest value the
        server reported must already be one of them, else the session is ended."""
        from . import gemini_subscription as text
        with self._lock:
            self.wanted[option_id] = set(values)
            kept = self._kept_locked()
            self._broken = self._broken or not kept   # Latched as it is decided: before anyone is told.
        if not kept:
            self._violate(text.NOT_KEPT)

    def observe(self, options):
        """The server reported ``options`` (an update, or a setter's answer, in the wire's order): each is now the
        latest value; one that is not wanted ends the session."""
        from . import gemini_subscription as text
        with self._lock:   # A full list: an option it leaves out is no longer there.
            listed = [option for option in options if isinstance(option, dict) and isinstance(option.get("id"), str)]
            self._latest = {option["id"]: option.get("currentValue") for option in listed}
            self._categories = {option["id"]: option.get("category") or option["id"] for option in listed}
            kept = self._kept_locked()
            self._broken = self._broken or not kept   # Latched as it is decided: before anyone is told.
        if not kept:
            self._violate(text.NOT_KEPT)

    def _kept_locked(self):
        """Every wanted option is in the server's last full list holding a wanted value, and (once settled) no option
        of the list that Angelo didn't configure changes what runs: a model option, a mode away from the default, or
        a thinking level when the person chose one. Nothing reported yet: kept."""
        from . import antigravity_session as session
        latest = self._latest
        if latest is None:
            return True
        if not all(key in latest and latest[key] in values for key, values in self.wanted.items()):
            return False
        if self._settled is None:
            return True
        for key, category in self._categories.items():
            if key not in self.wanted and (category == "model" or (category == "thought_level" and self._settled) or (
                    category == "mode" and session.normalized(latest.get(key)) != session.DEFAULT_MODE)):
                return False
        return True

    def permission(self, params, roster=()):
        """Every ``session/request_permission`` (module docstring). ``roster``: the tools Angelo may allow now, which
        the caller gives only for a request naming the published session during a live turn of its process (the
        tools that session's server listed, among the tools the request allows); empty allows nothing. Allowed once
        (``allow_once``) only for exactly one of those tools (``own_request``) whose call this session never reported
        as anything else, with an option id no other option shares; every other request is rejected once (else
        always), or cancelled when no rejection can be told apart. Malformed input is never more than a rejection."""
        try:
            return self._permission(params, frozenset(roster or ()) & self.names)
        except Exception:   # noqa: BLE001 - never an approval, and never the session's end, for what can't be read.
            try:   # Its call id, when it has one, is decided for good: a corrected repeat is never approved.
                identity = params["toolCall"]["toolCallId"]
                if isinstance(identity, (str, int)) and not isinstance(identity, bool):
                    with self._lock:
                        self._calls.setdefault(identity, {"turn": self._turn})["permission"] = "cancelled"
            except Exception:   # noqa: BLE001
                pass
            return ("result", {"outcome": {"outcome": "cancelled"}})

    def _permission(self, params, roster):
        params = params if isinstance(params, dict) else {}
        tool_call = params.get("toolCall")
        call = tool_call if isinstance(tool_call, dict) else {}
        options = params.get("options") if isinstance(params.get("options"), list) else []
        ids = {}
        for option in options:
            if isinstance(option, dict) and isinstance(option.get("optionId"), str):
                ids[option["optionId"]] = ids.get(option["optionId"], 0) + 1

        def pick(kind):   # The first option of ``kind`` whose id is non-empty, sendable and no other option's.
            for option in options:
                if isinstance(option, dict) and option.get("kind") == kind and isinstance(option.get("optionId"), str):
                    identity = option["optionId"]
                    if identity and ids.get(identity) == 1 and _sendable(identity):
                        return identity
            return None
        own = own_request(tool_call, roster, self.server) if roster else None
        identity = call.get("toolCallId") if isinstance(call.get("toolCallId"), (str, int)) and not isinstance(
            call.get("toolCallId"), bool) else None
        with self._lock:
            if own is not None and self._contradicted_locked(identity, own):
                own = None
            allow = pick("allow_once") if own is not None else None
            if identity is not None:   # One decision per call id, in the turn it was first seen in, for good.
                record = self._calls.setdefault(identity, {})
                record.setdefault("turn", self._turn)
                record["permission"] = "allowed" if allow is not None else "denied"
            if allow is not None:
                self.allowed.append((own, identity, self._turn))
            else:
                self.denied.append((call.get("title") if isinstance(call.get("title"), str) else "",
                                    call.get("kind") if isinstance(call.get("kind"), str) else None,
                                    identity, self._turn))
        if allow is not None:
            with self._lock:
                self.allowed_options.add(allow)
            return ("result", {"outcome": {"outcome": "selected", "optionId": allow}})
        chosen = pick("reject_once") or pick("reject_always")
        if chosen is None:
            return ("result", {"outcome": {"outcome": "cancelled"}})
        return ("result", {"outcome": {"outcome": "selected", "optionId": chosen}})

    def _contradicted_locked(self, identity, tool):
        """Whether this session already said something of call ``identity`` other than a pending call of ``tool`` in
        this turn: another turn, an earlier permission decision, or any latched fact against it (``_conflict``)."""
        known = self._calls.get(identity)
        if known is None:
            return False
        if known.get("turn") != self._turn or "permission" in known:
            return True
        return self._conflict(known, tool, exact=True)

    def _conflict(self, known, tool, exact):
        """Whether a call's latched facts say anything other than a call of ``tool``: a finished or failed state
        (for a permission), malformed or too many reports, a kind other than an MCP tool's, a structured name naming
        anything else (``exact``: only the CLI's exact spellings), or a title that doesn't show ``tool``."""
        if known.get("malformed") or known.get("overflow") or (exact and known.get("terminal")):
            return True
        if any(kind != "other" if exact else not _own_kind(kind) for kind in known.get("kinds", ())):
            return True   # A permission: exactly "other"; a completion: an MCP tool's kind (OWN_KINDS) or thinking.
        for name in known.get("names", ()):
            named = _exact(name, self.names, self.server) if exact else own_tool(
                {"kind": "other", "_meta": {"toolName": name}}, self.names, self.server)
            if named != tool:
                return True
        return not all(_shows(identifiers, tool, self.server) for identifiers in known.get("titles", ()))

    @property
    def turn(self):
        """This session's current turn number (``new_turn``): what a report is attributed to when it is received."""
        with self._lock:
            return self._turn

    def remember_replayed(self, update):
        """A tool call reported in ``session/load``'s replay: an earlier session's call, never one to approve."""
        identity = update.get("toolCallId") if isinstance(update, dict) else None
        if isinstance(identity, (str, int)) and not isinstance(identity, bool):
            with self._lock:
                self._calls.setdefault(identity, {"turn": -1})["terminal"] = True

    def update(self, update, at=None):
        """Watch one ``session/update``."""
        from . import gemini_subscription as text
        kind = update.get("sessionUpdate")
        if kind in ("tool_call", "tool_call_update"):
            problem = self._tool_report(update, at)
            if problem is not None:
                self._violate(text.NATIVE_TOOL_RAN, tool=problem)
        elif kind == "config_option_update":
            self.observe(update.get("configOptions") if isinstance(update.get("configOptions"), list) else [])
        elif kind == "current_mode_update":
            from . import antigravity_session as session
            with self._lock:   # Judged and latched under the admission lock, as every check (r9).
                moved = session.normalized(update.get("currentModeId")) != session.DEFAULT_MODE
                self._broken = self._broken or moved
            if moved:
                self._violate(text.NOT_KEPT)

    def _tool_report(self, update, at=None):
        """What a tool report breaks (a short title for the message), or None. A call's state lasts past its
        completion: whatever a later report says is judged against the call as completed and credited. ``at``: the
        turn the report was received in (its connection's notification, read with the turn: ``antigravity_launch``)."""
        identity = update.get("toolCallId")
        tracked = isinstance(identity, (str, int)) and not isinstance(identity, bool)
        with self._lock:
            known = self._calls.setdefault(identity, {}) if tracked else {}
            known.setdefault("turn", self._turn if at is None else at)   # The turn first reported in, for good.
            for field in ("title", "kind", "_meta", "status", "name"):   # The latest of each, never a cut text
                if update.get(field) is not None:                       # (_latest, r37 SHOULD 1).
                    known[field] = _latest(field, update[field])
            if isinstance(update.get("title"), str):
                known["display"] = update["title"][:120]   # For the message only; never read as identity.
            # Latched for permission and completion: what any report ever said, never overwritten by a later one,
            # each fact admitted only within the call's and the session's budgets (``_retain_locked``): past them
            # the call is ``overflow``, itself a contradiction (bounded memory, r35 #13).
            if "kind" in update:
                self._retain_locked(known, "kinds", update["kind"])   # Present, even null: a kind it said.
            if "title" in update:
                self._retain_locked(known, "titles", update["title"])
            if "name" in update:
                self._retain_locked(known, "names", update["name"])
            if "_meta" in update:
                meta = update["_meta"]
                if isinstance(meta, dict):
                    for key in ("toolName", "tool_name", "name"):
                        if key in meta:
                            self._retain_locked(known, "names", meta[key])
                else:   # Present but not an object (null included): unreadable identity.
                    known["malformed"] = True
            for key in ("rawInput", "args"):   # The call's arguments as reported, each kind of evidence kept
                if key in update and tracked:   # (an untracked report is never credited: nothing to keep).
                    self._retain_locked(known, "evidence:" + key, update[key], single=True)
            if "status" in update and not (isinstance(update["status"], str) and update["status"] in PENDING):
                known["terminal"] = True
            if update.get("status") == "completed":
                known["completed"] = True
            if not known.get("completed"):
                if known.get("terminal"):   # Failed or cancelled: nothing more to compare its arguments with.
                    self._settle_locked(known)
                return None
            name = own_tool(known, self.names, self.server)
            if name is not None and self._conflict(known, name, exact=False):
                name = None   # A report that said anything else of this call: nobody's.
            credited = known.get("credited")
            if credited is not None:
                if name == credited and self._evidence_matches(name, known, known["served_args"], absent_ok=True):
                    self._settle_locked(known)
                    return None   # A repeated report of a credited call, still naming the same tool and arguments.
            elif name is not None and tracked and known["turn"] == self._turn:
                matched = self._match_locked(name, known)
                if matched is not None:
                    known["credited"], known["served_args"] = name, matched
                    self._settle_locked(known)
                    return None
            elif (name is None and known.get("kind") in HARMLESS_KINDS and not known.get("names")
                  and not known.get("malformed") and not known.get("overflow")
                  and all(kind is None or kind in HARMLESS_KINDS for kind in known.get("kinds", ()))):
                self._settle_locked(known)
                return None
            self._broken = True
            self._settle_locked(known)
            return str(known.get("display") or known.get("kind") or "")[:120]

    def _match_locked(self, name, call):
        """Consume this turn's admitted call of ``name`` whose arguments every argument report of ``call`` matches
        (``_evidence_matches``). The served arguments, or None."""
        waiting = self._served.get(name) or []
        for index, arguments in enumerate(waiting):
            if self._evidence_matches(name, call, arguments):
                del waiting[index]
                return arguments
        return None

    def _evidence_matches(self, name, call, served, absent_ok=False):
        """Every argument report the call holds (``rawInput`` and ``args``, the latest of each, until it settles) is
        the served call's (``_same_call``); a call that reported none is compared as reporting no arguments (r35 #10),
        except, with ``absent_ok``, a credited call's later report that says nothing new."""
        reports = [call[key] for key in ("evidence:rawInput", "evidence:args") if key in call]
        if not reports and absent_ok:
            return True
        return all(self._same_call(name, reported, served) for reported in (reports or [{}]))

    def _retain_locked(self, known, key, value, single=False):
        """Identity facts (``kinds``, ``names``, ``titles`` as identifier sets): small, de-duplicated, at most
        ``LATCHED`` distinct per call; an unreadable one marks the call ``malformed``. Argument evidence (``single``):
        the latest value of each kind, counted by the bytes actually retained (a replaced value's are given back)
        each value within ``CALL_BYTES`` and all unsettled calls' within ``SESSION_BYTES``, released when the call settles
        (``_settle_locked``); past a budget the call is ``overflow``. Both are contradictions (r36)."""
        if single:
            sizes = known.setdefault("sizes", {})
            size, old = _size(value), sizes.get(key, 0)
            total = known.get("bytes", 0) - old + size
            if size > CALL_BYTES or self._retained - old + size > SESSION_BYTES:
                known["overflow"] = True
                return
            sizes[key], known["bytes"], known[key] = size, total, value
            self._retained += size - old
            return
        if key == "titles":
            value = _identifiers(value)
            readable = value is not None
        elif key == "names":
            readable = isinstance(value, str) and len(value) <= IDENTIFIER_LIMIT
        else:   # kinds: absent-as-null included
            readable = value is None or (isinstance(value, str) and len(value) <= IDENTIFIER_LIMIT)
        if not readable:
            known["malformed"] = True
            return
        facts = known.setdefault(key, set())
        if value not in facts and len(facts) >= LATCHED:
            known["overflow"] = True   # A new fact past the cap is never kept: the call contradicts itself.
            return
        facts.add(value)

    def _settle_locked(self, known):
        """A call credited or finished: its retained argument evidence is released (its budget given back)."""
        for key in ("evidence:rawInput", "evidence:args"):
            known.pop(key, None)
        self._retained -= known.pop("bytes", 0)
        known.pop("sizes", None)

    def _same_call(self, name, reported, served):
        """Whether reported arguments are the served call's (coordinator ruling, 2026-12-01): every key Angelo's
        server received and every key ``name``'s schema declares must be present in both or neither, and equal; a key
        only in the report that the schema doesn't declare is the CLI's own annotation and is ignored (the live
        proof's agy 1.5.21 reported one it never sent). Anything not an object on either side: equal as a whole."""
        if not (isinstance(reported, dict) and isinstance(served, dict)):
            return _canonical(reported) == _canonical(served)
        declared = self._declared(name) or frozenset()
        for key in set(served) | set(declared):
            if (key in reported) != (key in served):
                return False
            if key in served and _canonical(reported[key]) != _canonical(served[key]):
                return False
        return True

    def _violate(self, reason, **fields):
        with self._lock:
            first = self.violation is None
            if first:
                self.violation = (reason, fields)
        if first:
            self._on_violation(reason, fields)


def _latest(field, value):
    """A report's latest ``field`` as kept for the checks: a text within ``IDENTIFIER_LIMIT`` as is; anything else
    never cut (a cut text could read as another name, r37 SHOULD 1) but ``UNREADABLE``, which names nothing and is no
    kind or status; ``_meta`` reduced to its name keys' readable texts (the unreadable ones latch ``malformed``)."""
    if field == "_meta":
        if not isinstance(value, dict):
            return {}
        return {key: value[key] for key in ("toolName", "tool_name", "name")
                if isinstance(value.get(key), str) and len(value[key]) <= IDENTIFIER_LIMIT}
    return value if isinstance(value, str) and len(value) <= IDENTIFIER_LIMIT else UNREADABLE


UNREADABLE = "(unreadable)"


def _size(value):
    """A retained value's size in bytes, as JSON: what its text costs to keep."""
    try:
        return len(_canonical(value).encode("utf-8", "surrogatepass"))
    except Exception:   # noqa: BLE001
        return CALL_BYTES + 1   # Unmeasurable: past any budget.


def _own_kind(kind):
    return kind is None or (isinstance(kind, str) and (kind in OWN_KINDS or kind in HARMLESS_KINDS))


def _sendable(text):
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:   # An unpaired surrogate: no reply could carry it.
        return False
    return True


def _canonical(arguments):
    import json
    try:
        return json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(arguments)
