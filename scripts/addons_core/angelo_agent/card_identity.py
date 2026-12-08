# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cards hold user data by identity (doc/angelo/ui_kit.rst, "Cards hold user data by identity").

A card that names objects, materials, cameras or images when the person asks, and acts on them later (a click,
a job's end), holds each by its ``ID.session_uid``: kept across a rename and an Undo, never another data-block's,
even one that later takes the old name in this or another scene. A held block is followed when renamed and is
None once deleted; the card then refuses with a clear reason. It is never looked up by name after the request.

``Held`` keeps the blocks under keys (their names when held, so a card's layout code keeps its lists of names as
labels) and resolves them all in one pass over their ``bpy.data`` collection. ``GONE`` is the one refusal every
card shows for a held block deleted since (an ``n_`` constant: translated where it is shown).
"""

from .ui_text import n_

GONE = n_("{name} was deleted since the card showed it, so nothing changed.")
ELSEWHERE = n_("{name} is no longer in the card's scene, so nothing changed.")


def uid(block):
    """The block's session id, or None for no block."""
    return getattr(block, "session_uid", None) if block is not None else None


def alive(block, session_uid):
    """``block`` while it is still the block with ``session_uid``, else None: a check, no lookup. Blender
    invalidates the Python object of a freed data-block (``BPY_id_release``: reading it raises ReferenceError, after
    a delete or an Undo that re-read it), so a block kept from an earlier draw is only ever used once it is proven
    still that block."""
    if block is None or session_uid is None:
        return None
    try:
        return block if block.session_uid == session_uid else None
    except ReferenceError:
        return None


def find(collection, session_uid, name=None):
    """The block in ``collection`` (a ``bpy.data`` collection or its name) with that session id, or None. ``name``:
    the name it was last seen under, tried first (``lookup``)."""
    if session_uid is None:
        return None
    return lookup(collection, {session_uid: name}).get(session_uid)


# Misses in named Main collections stay cached until Undo, Redo, load, or a private stage moves across Main.
_GONE = {"epoch": None, "gone": set()}
_stage_revision = 0


def stage_membership_changed():
    """Detach and attach move IDs without changing their session UIDs or the document epoch."""
    global _stage_revision
    _stage_revision += 1
    _GONE["gone"].clear()


def _epoch():
    """The document epoch, or None where it can't be read (a host test's stand-in): then nothing is cached."""
    try:
        from .scene_queries import document_epoch
        return document_epoch()
    except Exception:   # noqa: BLE001 - without an epoch, a gone block is simply searched for again.
        return None


def lookup(collection, wanted):
    """``{session id: block}`` for ``wanted`` (``{session id: name last seen}``), found by identity at the cost of
    a name lookup each when the name still matches. Misses share one scan that stops once all are found. Only
    named Main collections can cache misses: a subset can regain a block without Undo."""
    blocks, gone = collection, None
    if isinstance(collection, str):
        import bpy
        blocks = getattr(bpy.data, collection)
        epoch = _epoch()
        if epoch is not None:
            if epoch != _GONE["epoch"]:
                _GONE.update(epoch=epoch, gone=set())
            gone = _GONE["gone"]
    found, misses = {}, set()
    for session_uid, name in wanted.items():
        if session_uid is None or (gone is not None and (collection, session_uid) in gone):
            continue
        candidate = blocks.get(name) if name else None
        if candidate is not None and candidate.session_uid == session_uid:
            found[session_uid] = candidate
        else:
            misses.add(session_uid)
    for block in (blocks if misses else ()):
        if block.session_uid in misses:
            found[block.session_uid] = block
            misses.discard(block.session_uid)
            if not misses:
                break
    if gone is not None:
        gone.update((collection, session_uid) for session_uid in misses)
    return found


class Held:
    """Blocks of one ``bpy.data`` collection held by identity, under keys (each block's name when held)."""

    def __init__(self, blocks=(), collection="objects"):
        self.collection = collection
        self.uids, self.names = {}, {}   # key -> session id; key -> its name when last seen.
        self.blocks = {}   # key -> the block last found (``alive`` proves it before each use).
        self.stage_revision = _stage_revision
        for block in blocks:
            self.add(block)

    def add(self, block):
        """Holds ``block``; returns its key. Two blocks of one name (a linked one beside a local one) get distinct
        keys. A plain name (a test's stand-in, never the app's own callers) is a key that holds nothing."""
        if isinstance(block, str):
            self.names.setdefault(block, block)
            return block
        key, number = block.name, 1
        while key in self.uids and self.uids[key] != block.session_uid:
            number += 1
            key = "%s (%d)" % (block.name, number)
        self.uids[key], self.names[key], self.blocks[key] = block.session_uid, block.name, block
        return key

    def keys(self):
        return list(self.uids)

    def holds(self, key):
        return key in self.uids

    def names_now(self, keys):
        """``(names, gone)``: the held blocks' names now, for an operator that takes names in the same call, and the
        keys whose blocks were deleted (their last names). A key that holds nothing stays as it is."""
        found = self.resolve(keys)
        gone = [self.names[key] for key in keys if self.holds(key) and found[key] is None]
        return [found[key].name if found[key] is not None else key for key in keys], gone

    def resolve(self, keys=None):
        """``{key: block or None}`` for ``keys`` (all by default; a key never held is None), each at the cost of a
        name lookup unless renamed or deleted (``lookup``); refreshes the names shown."""
        keys = list(self.uids) if keys is None else list(keys)
        if self.stage_revision != _stage_revision:
            self.blocks.clear()
            self.stage_revision = _stage_revision
        found = dict.fromkeys(keys)
        for key in keys:   # The blocks found before, still themselves: no lookup at all (each draw's case).
            if key in self.uids:
                found[key] = alive(self.blocks.get(key), self.uids[key])
        wanted = {self.uids[key]: self.names.get(key) for key in keys if key in self.uids and found[key] is None}
        hits = lookup(self.collection, wanted) if wanted else {}
        for key in keys:
            block = found[key] or hits.get(self.uids.get(key))
            self.blocks[key] = block
            if block is not None:
                found[key], self.names[key] = block, block.name
        return found

    def get(self, key):
        """The held block, followed through renames, or None (deleted, or never held)."""
        return self.resolve([key]).get(key)

    def name(self, key):
        """The held block's name now, or the last one seen when it is gone (never another block's)."""
        if key in self.uids:
            self.get(key)
            return self.names[key]
        return key

    def label(self, key):
        """The name last seen for ``key`` (no lookup: ``resolve`` refreshes it, as a card does once per draw)."""
        return self.names.get(key, key)

    def missing(self, keys=None):
        """The keys whose blocks are gone, in order."""
        return [key for key, block in self.resolve(keys).items() if block is None]


class Ref:
    """One block held by identity: ``get()`` is the block (followed through renames) or None once deleted; ``name``
    its name now, or the last one seen when gone (never another block's). Falsy when nothing was held."""

    def __init__(self, block, collection="objects"):
        """``block``: the block, None, or a plain name (a test's stand-in: shown, never found)."""
        named = isinstance(block, str)
        self.collection, self.uid = collection, None if named else uid(block)
        self.last = block if named else (block.name if block is not None else "")
        self.block = None if named else block   # The block last found (``alive`` proves it before each use).
        self.stage_revision = _stage_revision

    def __bool__(self):
        return self.uid is not None

    def get(self):
        if self.stage_revision != _stage_revision:
            self.block, self.stage_revision = None, _stage_revision
        found = alive(self.block, self.uid)   # Each draw's case: no lookup.
        if found is None:   # Deleted, re-read by Undo, or never found: by name, then by identity (``lookup``).
            found = self.block = find(self.collection, self.uid, self.last)
        if found is not None:
            self.last = found.name
        return found

    @property
    def name(self):
        """Its name now (one ``get``); a caller that also needs the block reads ``get()`` once and its name."""
        self.get()
        return self.last
