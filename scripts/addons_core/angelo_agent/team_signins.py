# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which sign-in each shared team credential belongs to: sign-in ids, lineage, tombstones (the record's additions).

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases".

Every Angelo window here shares three fixed OS-store items (slots): the refresh token (``refresh``), the access item
(``access``, which names the refresh token it was issued with by fingerprint) and the coding agents' grant key
(``grant``). Nothing in them says which sign-in they belong to, so this build gives every sign-in an id (``sid``) and
keeps, in the shared record (``team_refresh_marks``, format unchanged: additions only, which older builds keep):

* ``signins``: ``{sid: {"gen", "t", "fps", "out", "ended", "why", "replaced", "replaced_by", "replaced_at",
  "legacy", "named_gone", "clean", "left", "retry"}}``: the generation the sign-in was created under and when it was
  accepted (``t``: the one cutoff a Sign Out compares, ``covers``), the fingerprints of its refresh tokens that may
  still be in a slot (``fps``, newest ``KEEP_FPS``), the generation its ending wrote (``out``), its tombstone
  (``ended``, ``why``; ``replaced`` when a newer sign-in took the refresh slot, ``replaced_by`` that one), whether its own
  grant item is gone, whether nothing of it was left at the last sweep (``clean``), and the sweep's backoff (``left``).
  Generations this build wrote are ``authored``; one it never wrote was moved by an older build
  (``moved_by_older_build``).
* ``signouts``: ``{op: {"t", "gen", "done", "clear"}}``: each Sign Out folded (its own time, the generation its fold
  wrote, whether every delete it covers was confirmed, whether it may erase items nobody can place: the record's
  generation at its fold was the one it was made under), and ``signed_out_at``, the newest folded Sign Out's own time
  (never the fold's). ``endings`` counts the writes that end, replace, displace, fold or confirm (never a mark or a
  rotation): a handout re-reads liveness only when it moved.
* ``outcomes``: ``{sid: {"why", "t"}}``: why a collected sign-in ended (newest ``KEEP_AUTHORED``), so a window still
  holding it reads the same reason after its tombstone is gone.
* ``slots``: ``{slot: {"sid", "gen", "pending", "prior", "prior_sid"}}``: the sign-in of this build's last confirmed
  write to the refresh slot (and the fixed grant slot, whose item there at that moment stays its earlier owner's:
  ``prior``), and a newer sign-in's first write not confirmed yet (``pending``). ``state`` is the one rule for whether
  a sign-in may still be used.
* ``indoubt``: ``{key: {"slot", "sid", "fp", "op", "t", "pid"}}``: store mutations a process gave up waiting for
  (``team_store_fence``).

An item belongs to the sign-in whose lineage holds its fingerprint; one no lineage holds is attributed by
``attribute`` (rules in its docstring); one nothing can attribute is left alone. Ending a sign-in writes a tombstone
that also marks every fingerprint of it spent (``spent``, which every build, older ones included, refuses to present),
and the sweep erases ended sign-ins' items. An ending that can't take the team lock is made durable first in a
create-only file (``team-ended/``), which the next lock holder folds into the record.

Pure functions on one console's record entry (the caller holds the team lock and saves), plus the ended files.
Standard library only; no bpy.
"""

import uuid

from .team_ended_files import ENDED_DIR, read_ended, remove_ended, write_ended  # noqa: F401 (their home)

SLOTS = ("refresh", "access", "grant")
KEEP_FPS = 32             # refresh fingerprints kept per sign-in (in-doubt ones are never dropped)
KEEP_COMPACT = 4          # ...of a tombstone with nothing left, kept only as evidence for its windows
BACKOFF_FIRST, BACKOFF_MAX = 60.0, 3600.0   # seconds between sweeps of a tombstone whose items couldn't be erased
FENCE_CAP = 30.0          # seconds a lock holder waits for its own store mutation (``team_account_owned``)
KEEP_AUTHORED = 64       # generations this build wrote, remembered (newest)
COLLECT_AFTER = FENCE_CAP + 60.0   # a tombstone with nothing left is dropped this long after its ending
INDOUBT_KEEP = 3600.0     # seconds an in-doubt mutation is waited for at most
ENDED, REPLACED, CURRENT = "ended", "replaced", "current"
_EMPTY_SLOT = {"sid": "", "gen": "", "pending": "", "prior": "", "prior_sid": "", "outcome": ""}
FAILED, MAYBE = "failed", "maybe"   # A pending first write's outcome (``write_outcome``); "" while one may be running.


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _text(value):
    return value if isinstance(value, str) else ""


def sanitize(entry):
    """Keep only well-formed additions (malformed ones are dropped: an item then has no lineage, and this build never
    erases an item it can't attribute). Returns ``entry``."""
    signins = entry.get("signins")
    clean = {}
    if isinstance(signins, dict):
        for sid, value in signins.items():
            if not isinstance(sid, str) or not isinstance(value, dict) or not isinstance(value.get("gen"), str):
                continue
            fps = value.get("fps")
            fps = {k: v for k, v in fps.items() if isinstance(k, str) and _number(v)} if isinstance(fps, dict) else {}
            clean[sid] = {"gen": value["gen"], "fps": fps, "out": _text(value.get("out")),
                          "ended": value.get("ended") if _number(value.get("ended")) else None,
                          "legacy": value.get("legacy") is True, "named_gone": value.get("named_gone") is True,
                          "replaced": value.get("replaced") is True, "why": _text(value.get("why")),
                          "replaced_by": _text(value.get("replaced_by")), "clean": value.get("clean") is True,
                          "replaced_at": value.get("replaced_at") if _number(value.get("replaced_at")) else None,
                          "t": value.get("t") if _number(value.get("t")) else 0.0,
                          "seen": [k for k in value["seen"] if isinstance(k, str)][-256:]
                          if isinstance(value.get("seen"), list) else None,
                          "left": value.get("left") if _number(value.get("left")) else None,
                          "retry": value.get("retry") if _number(value.get("retry")) else None}
    entry["signins"] = clean
    slots = entry.get("slots")
    entry["slots"] = {
        k: {key: (v.get(key) if v.get(key) in {FAILED, MAYBE} else "") if key == "outcome" else _text(v.get(key))
            for key in _EMPTY_SLOT}
        for k, v in (slots.items() if isinstance(slots, dict) else ())
        if k in SLOTS and isinstance(v, dict)}
    authored = entry.get("authored")
    authored = {k: v for k, v in authored.items() if isinstance(k, str) and _number(v)} \
        if isinstance(authored, dict) else {}
    entry["authored"] = dict(sorted(authored.items(), key=lambda item: item[1])[-KEEP_AUTHORED:])
    signouts = entry.get("signouts")   # Sign Out operation -> {its own time, the generation its fold wrote}.
    receipts = {}
    for key, value in (signouts.items() if isinstance(signouts, dict) else ()):
        if isinstance(key, str) and isinstance(value, str):   # Before 2.3.0 r6: the generation only.
            receipts[key] = {"gen": value, "t": 0.0, "done": True, "clear": False}
        elif isinstance(key, str) and isinstance(value, dict) and isinstance(value.get("gen"), str):
            receipts[key] = {"gen": value["gen"], "t": value.get("t") if _number(value.get("t")) else 0.0,
                             "done": value.get("done") is not False, "clear": value.get("clear") is True}
    entry["signouts"] = _keep_receipts(receipts)
    entry["endings"] = entry.get("endings") if isinstance(entry.get("endings"), int) and not isinstance(
        entry.get("endings"), bool) else 0
    outcomes = entry.get("outcomes")
    entry["outcomes"] = dict(sorted(
        ((k, {"why": _text(v.get("why")), "t": v.get("t") if _number(v.get("t")) else 0.0})
         for k, v in (outcomes.items() if isinstance(outcomes, dict) else ()) if isinstance(k, str) and isinstance(v, dict)),
        key=lambda item: item[1]["t"])[-KEEP_AUTHORED:])
    entry["signed_out_at"] = entry.get("signed_out_at") if _number(entry.get("signed_out_at")) else 0.0
    indoubt = entry.get("indoubt")
    entry["indoubt"] = {k: v for k, v in (indoubt.items() if isinstance(indoubt, dict) else ())
                        if isinstance(k, str) and isinstance(v, dict) and v.get("slot") in SLOTS and _number(v.get("t"))}
    return entry


def _keep_receipts(receipts):
    """The newest ``KEEP_AUTHORED`` receipts by their Sign Out's own time, and every one not done yet."""
    ordered = sorted(receipts.items(), key=lambda item: item[1]["t"])
    newest = {key for key, _value in ordered[-KEEP_AUTHORED:]}
    return {key: value for key, value in ordered if key in newest or not value["done"]}


def ending(entry):
    """Count a write that ends, replaces, displaces, folds or confirms (``endings``)."""
    entry["endings"] = entry.get("endings", 0) + 1


def owner(entry, fp):
    """The sign-in whose lineage holds ``fp``, or ""."""
    if fp:
        for sid, value in entry["signins"].items():
            if fp in value["fps"]:
                return sid
    return ""


def ended(entry, sid, ended_files=frozenset()):
    """A tombstone, an ended file not folded yet, or a sign-in id the record no longer has (collected, or a repair
    replaced the record). Folded receipts take precedence over lingering files for duplicate operation IDs."""
    value = entry["signins"].get(sid)
    pending = ended_files.get("*", ()) if isinstance(ended_files, dict) else ()
    if bool(sid) and value is not None:
        receipts = entry["signouts"]
        if any(covers(key, receipts[key]["t"] if key in receipts else at, value) for key, at in pending):
            return True   # A Sign Out written and not folded yet: every sign-in accepted at or before it.
    return bool(sid) and (sid in ended_files or value is None or value["ended"] is not None)


def state(entry, sid, ended_files=frozenset()):
    """The one rule for whether sign-in ``sid`` may still be used: ENDED (``ended``); CURRENT when it owns the refresh
    slot (its confirmed sign-in, which stays current while a newer sign-in's first write is only pending) or is that
    pending sign-in, or when nothing owns the slot yet; else REPLACED (a newer sign-in took the slot or its pending
    first write over)."""
    if not sid or ended(entry, sid, ended_files):
        return ENDED
    mark = entry["slots"].get("refresh") or _EMPTY_SLOT
    if sid in (mark["sid"], mark["pending"]) or not (mark["sid"] or mark["pending"]):
        return CURRENT
    return REPLACED


def covers(op_key, op_time, value):
    """The one rule for which sign-ins a Sign Out (operation ``op_key``, made at ``op_time``) ends: those it came after.
    Ordered by evidence, never by the clock: a sign-in records the Sign Outs it saw when it was accepted (``seen``), and
    one it saw came before it. A sign-in with no such record (an older build's, adopted under a legacy id) falls back
    to its time (``t``; 0 when minted under a generation a Sign Out was made under). A sign-in made after a Sign Out is
    never ended, erased or relabelled by it, however late it is folded."""
    seen = value.get("seen")
    if seen is not None:
        return op_key not in seen
    return value.get("t", 0.0) <= op_time


def author(entry, generation, now):
    """Record that this build wrote ``generation`` (a new sign-in's bump, a Sign Out's): kept apart from the sign-ins,
    so neither a legacy id adopted under an older build's generation nor a tombstone's collection changes who wrote
    it."""
    entry["authored"][generation] = now
    if len(entry["authored"]) > KEEP_AUTHORED:
        entry["authored"] = dict(sorted(entry["authored"].items(), key=lambda item: item[1])[-KEEP_AUTHORED:])


def moved_by_older_build(entry):
    """Whether the record's generation was written by an older build (its sign-in or its Sign Out): this build never
    wrote it (``authored``; for records from before that field, a non-legacy sign-in's ``gen`` or ``out``)."""
    generation = entry["gen"]
    if generation in entry["authored"]:
        return False
    return not any(generation in (value["gen"], value["out"])
                   for value in entry["signins"].values() if not value["legacy"])


def _blank(generation, t, legacy=False, seen=None):
    return {"gen": generation, "fps": {}, "out": "", "ended": None, "legacy": legacy, "named_gone": False,
            "replaced": False, "why": "", "replaced_by": "", "replaced_at": None, "clean": False, "t": t,
            "seen": seen, "left": None, "retry": None}


def create(entry, generation, now, legacy=False, sid=None, t=None, seen=None):
    """A sign-in id (``sid``: the one a window gave it when the browser sign-in was accepted; ``t``: then; ``seen``:
    the Sign Outs it saw then, ``covers``)."""
    sid = sid or uuid.uuid4().hex
    entry["signins"][sid] = _blank(generation, now if t is None else t, legacy,
                                   None if seen is None else sorted(seen))
    return sid


def add(entry, sid, fp, now):
    """``fp`` is ``sid``'s (write-ahead, or attribution). A fingerprint added to an ended sign-in is spent at once.
    Returns False when ``sid`` is ended (a writer then writes nothing)."""
    value = entry["signins"].get(sid)
    if value is None or not fp:
        return False
    value["fps"][fp] = now
    if len(value["fps"]) > KEEP_FPS:   # The oldest go first; one an in-doubt mutation names stays.
        pinned = {item.get("fp") for item in entry["indoubt"].values()}
        drop = [k for k, _at in sorted(value["fps"].items(), key=lambda item: item[1]) if k not in pinned]
        for k in drop[:len(value["fps"]) - KEEP_FPS]:
            del value["fps"][k]
    if value["ended"] is not None:
        entry["spent"][fp] = now
        value["clean"] = False   # Something of it may be in a slot again: the sweep comes back.
        return False
    return True


def end(entry, sid, now, out="", replaced=False, why=""):
    """Tombstone ``sid`` and mark every fingerprint of it spent (in the caller's one record write). ``out``: the
    generation the ending wrote (a Sign Out's bump). ``replaced``: a newer
    sign-in took the refresh slot (windows on it move to that one; nobody signed out). ``why``: "sign_out" for a Sign
    Out (its windows say they were signed out), else the console or a lost answer ended it (they say it was lost)."""
    value = entry["signins"].get(sid)
    if value is None:
        value = entry["signins"][sid] = _blank("", 0.0)
    if value["ended"] is None:
        value["ended"], value["replaced"], value["why"] = now, replaced, why
        ending(entry)
    if out:
        value["out"] = out
    for fp in value["fps"]:
        entry["spent"][fp] = now


def pending(entry, slot, sid, now=0.0):
    """``sid``'s first write to ``slot`` is pending. Another pending sign-in it displaces can never confirm (a newer
    sign-in came after it): it is replaced (tombstoned, ``replaced_by`` the new one)."""
    mark = entry["slots"].setdefault(slot, dict(_EMPTY_SLOT))
    displaced = mark["pending"]
    mark["pending"], mark["outcome"] = sid, ""
    ending(entry)
    if displaced and displaced != sid and displaced != mark["sid"] and displaced in entry["signins"]:
        entry["signins"][displaced]["replaced_by"] = sid
        end(entry, displaced, now, replaced=True)


def confirm(entry, slot, sid, now, held_fp="", replace=True):
    """``sid``'s write to ``slot`` landed: it owns the slot from now on. The refresh slot's previous owner is replaced
    (tombstoned, without a new generation), unless ``replace`` is False (a legacy id for an item an older build wrote:
    nothing is inferred about the sign-in before it). For the fixed grant slot, which this build never writes,
    ``held_fp`` is the item there now: it stays its earlier owner's (evidence, never a guess), and only a later item is
    ``sid``'s."""
    previous = entry["slots"].get(slot) or dict(_EMPTY_SLOT)
    value = entry["signins"].get(sid)
    if value is None:
        return
    # Another sign-in's first write still pending stays pending (the owner renewing doesn't cancel it).
    mark = {"sid": sid, "gen": value["gen"], "pending": "" if previous["pending"] == sid else previous["pending"],
            "prior": "", "prior_sid": "", "outcome": "" if previous["pending"] == sid else previous["outcome"]}
    if slot == "grant":
        mark["prior"] = held_fp
        mark["prior_sid"] = previous["sid"] if held_fp and held_fp != previous["prior"] else previous["prior_sid"]
    if mark != previous:
        ending(entry)
    entry["slots"][slot] = mark
    if slot == "refresh" and previous["sid"] and previous["sid"] != sid and previous["sid"] in entry["signins"]:
        entry["signins"][previous["sid"]]["replaced_by"] = sid   # Followed to learn why its windows' sign-in ended.
        entry["signins"][previous["sid"]]["replaced_at"] = now
        for value in entry["signins"].values():   # The chain collapses: every earlier one points at the new head.
            if value["replaced_by"] == previous["sid"]:
                value["replaced_by"] = sid
        if replace:
            end(entry, previous["sid"], now, replaced=True)


def attribute(entry, slot, fp, now, *, mint=True, generation=None, made_under=frozenset()):
    """The sign-in an item in ``slot`` with fingerprint ``fp`` belongs to, recording ``fp`` in its lineage; "" when
    nothing can tell. Ended state never stops attribution (an ended sign-in's item is then spent at once). In order:
    (0) a lineage holds ``fp``; for the fixed grant slot, the item that was there when the slot was confirmed is its
    earlier owner's; (1) the slot's confirmed sign-in, when the generation (``generation``: the one the items were
    written under, before an ending moves it) is that sign-in's own, its ending's, or a pending first write's (every
    move since was this build's): an older build rotated or wrote for that sign-in; (2) with ``mint``, a new legacy
    sign-in for it (an upgrade, an older build's sign-in, or an item nothing else can place: availability), confirmed in
    the refresh slot only when the item is there, ending nothing (no inference about the sign-in before it). Its place
    in time comes from its generation: minted under one a Sign Out was made under (``made_under``), it existed then, so
    that Sign Out covers it (``t`` 0); otherwise it counts from now."""
    found = owner(entry, fp)
    if found or not fp:
        return found
    generation = entry["gen"] if generation is None else generation
    mark = entry["slots"].get(slot) or dict(_EMPTY_SLOT)
    if slot == "grant" and mark["prior"] and fp == mark["prior"]:
        return mark["prior_sid"]
    sid = mark["sid"]
    value = entry["signins"].get(sid)
    waiting = {entry["signins"][p]["gen"] for p in [mark["pending"]] if p in entry["signins"]}
    if value is not None and generation in {mark["gen"], value["out"]} | waiting:
        add(entry, sid, fp, now)
        return sid
    if mint:
        sid = create(entry, generation, now, legacy=True, t=0.0 if generation in made_under else now)
        add(entry, sid, fp, now)
        if slot == "refresh":
            confirm(entry, "refresh", sid, now, replace=False)
        return sid
    return ""


def write_outcome(entry, sid, outcome):
    """What the writes of pending sign-in ``sid`` to the refresh slot came to: ``FAILED`` (every one so far skipped or
    refused for certain: nothing of it is there, so its marker blocks no other sign-in's write, ``blocking_pending``),
    ``MAYBE`` (one may have landed: a timeout after dispatch, an answer lost; it stays so, whatever a later attempt
    says, until the slot is conclusively observed with writes settled or the write confirmed), or "" (an attempt is
    about to run: it may land). True when it changed."""
    mark = entry["slots"].get("refresh")
    if not sid or mark is None or mark["pending"] != sid or mark["outcome"] == MAYBE or mark["outcome"] == outcome:
        return False
    mark["outcome"] = outcome
    ending(entry)
    return True


def blocking_pending(entry, sid, files=None):
    """Another live sign-in's first write pending in the refresh slot that may have landed there (an unreadable slot
    is then never written over); one whose write failed for certain, or that ended, blocks nothing."""
    mark = entry["slots"].get("refresh") or _EMPTY_SLOT
    waiting = mark["pending"]
    return (bool(waiting) and waiting != sid and mark["outcome"] != FAILED
            and state(entry, waiting, files or {}) == CURRENT)


def end_all(entry, now, out="", ops=None):
    """Sign Outs (``ops``: ``[(key, time)]``; None: everything): the person signed this computer out of the team, so
    every sign-in id one covers (``covers``) and not ended yet ends, current and pending alike, as every older build's
    Sign Out does; one made after them is left alone. Returns the ids it ended."""
    ending = [sid for sid, value in entry["signins"].items() if value["ended"] is None
              and (ops is None or any(covers(key, at, value) for key, at in ops))]
    for sid in ending:
        end(entry, sid, now, out=out, why="sign_out")
    return ending


def confirmed_by_store(entry, fp, now, settled=False):
    """Reconcile a pending refresh-slot sign-in against a conclusive read of the slot (fingerprint ``fp``, "" when
    empty). Holding a token of the pending sign-in's lineage confirms it (the sign-in it replaces is replaced).
    Otherwise, when ``settled`` (every outstanding store mutation has finished), an uncertain or unfinished pending
    write conclusively did not land and resolves to ``FAILED`` (nonblocking). True when the slot changed."""
    mark = entry["slots"].get("refresh") or _EMPTY_SLOT
    pending = mark["pending"]
    if not pending or pending == mark["sid"] or ended(entry, pending):
        return False
    if fp and owner(entry, fp) == pending:
        confirm(entry, "refresh", pending, now)
        return True
    if settled and mark["outcome"] != FAILED:
        mark["outcome"] = FAILED
        ending(entry)
        return True
    return False


def due(entry, now):
    """Ended sign-ins whose items the sweep should look for now (a tombstone with ``left`` backs off; one an in-doubt
    mutation names is due again)."""
    named = {item.get("sid") for item in entry["indoubt"].values()}
    return [sid for sid, value in entry["signins"].items()
            if (value["ended"] is not None and not value["clean"] and (value["retry"] is None or value["retry"] <= now))
            or (value["ended"] is not None and sid in named)
            or (value["replaced_by"] and value["ended"] is None and not value["named_gone"])]


def left(entry, sid, now, any_left):
    """After a sweep: back off a tombstone whose items weren't all erased; clear it when nothing was left."""
    value = entry["signins"].get(sid)
    if value is None:
        return
    if any_left:
        previous = (value["retry"] - value["left"]) if value["left"] is not None and value["retry"] else 0.0
        wait = min(BACKOFF_MAX, max(BACKOFF_FIRST, 2 * previous))   # 1 min, 2, 4, ... 1 h
        value["left"], value["retry"] = now, now + wait
    else:
        value["left"] = value["retry"] = None
        value["clean"] = value["ended"] is not None   # Nothing left: quiet until something of it comes back.
        if value["clean"] and value["named_gone"]:   # Kept only as evidence (a live successor): compact to the newest
            value["fps"] = dict(sorted(value["fps"].items(), key=lambda item: item[1])[-KEEP_COMPACT:])   # few
            # fingerprints, which still tell a window holding its last token whose it was; spent marks all stay.


def successor_live(entry, sid, ended_files=frozenset()):
    """Whether a sign-in on ``sid``'s replacement chain (``replaced_by``, followed to its end) is not ended: its windows
    wait for that one (it may hold the only live token), however many replacements came between."""
    seen = {sid}
    sid = (entry["signins"].get(sid) or {}).get("replaced_by", "")
    while sid and sid not in seen:
        seen.add(sid)
        if state(entry, sid, ended_files) != ENDED:
            return True
        sid = (entry["signins"].get(sid) or {}).get("replaced_by", "")
    return False


def _gone_at(value):
    """When a sign-in stopped being usable: its tombstone, or (a legacy replacement ends nothing) its replacement."""
    return value["ended"] if value["ended"] is not None else value["replaced_at"]


def collectible(entry, now):
    """Ids whose entry ``collect`` may drop once the slots are read: ended (or replaced by a legacy id, which ends
    nothing), ``COLLECT_AFTER`` passed, nothing left to erase, their own grant item gone, no live successor, and not
    the explanation of the current generation. The compaction pass runs while one exists (clean tombstones included)."""
    named = {value.get("sid") for value in entry["indoubt"].values()}
    return [sid for sid, value in entry["signins"].items()
            if _gone_at(value) is not None and now - _gone_at(value) >= COLLECT_AFTER and sid not in named
            and (value["ended"] is not None or value["replaced_by"])
            and value["out"] != entry["gen"]   # It still explains the current generation (late landings).
            and value["left"] is None and value["named_gone"]
            and not ((value["replaced"] or value["replaced_by"]) and successor_live(entry, sid))]


def collect(entry, held_fps, now, slots_read=True):
    """Drop entries nothing refers to any more (``collectible``, and no slot holds one of their fingerprints;
    ``slots_read``: every slot, refresh and access, could be read, else nothing is collected). Each leaves its terminal
    reason in ``outcomes`` (``why_ended``). Their spent marks stay (pruned with ``KEEP``)."""
    if not slots_read:
        return
    for sid in [sid for sid in collectible(entry, now) if not (set(entry["signins"][sid]["fps"]) & held_fps)]:
        entry["outcomes"][sid] = {"why": why_ended(entry, sid), "t": now}
        del entry["signins"][sid]
        ending(entry)
        for slot, mark in list(entry["slots"].items()):
            if mark["sid"] == sid:
                if mark["pending"] and mark["pending"] != sid:   # A pending successor's first write stays pending.
                    entry["slots"][slot] = dict(_EMPTY_SLOT, pending=mark["pending"], outcome=mark["outcome"])
                else:
                    del entry["slots"][slot]
    if len(entry["outcomes"]) > KEEP_AUTHORED:
        entry["outcomes"] = dict(sorted(entry["outcomes"].items(), key=lambda item: item[1]["t"])[-KEEP_AUTHORED:])


def protected(entry, fp):
    """Whether ``fp`` belongs to an ended sign-in: its spent mark is the ending's and never comes off (``unmark``)."""
    sid = owner(entry, fp)
    return bool(sid) and entry["signins"][sid]["ended"] is not None


def why_ended(entry, sid):
    """Why sign-in ``sid``'s windows lost it: "sign_out" when a Sign Out ended it or the sign-in that replaced it (the
    replacement chain is followed), else "" (the console, a lost answer, or still live)."""
    seen = set()
    while sid and sid not in seen:
        seen.add(sid)
        value = entry["signins"].get(sid)
        if value is None:   # Collected: the reason it left (``outcomes``).
            return (entry["outcomes"].get(sid) or {}).get("why", "")
        if value.get("why") == "sign_out":
            return "sign_out"
        sid = value.get("replaced_by", "")
    return ""
