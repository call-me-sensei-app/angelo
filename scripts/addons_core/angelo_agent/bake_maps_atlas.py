# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One texture set for several targets (``atlas``): each target's bakes merged into the set's arrays. numpy only.

Contract: doc/angelo/long_jobs.rst, "One texture set for several objects". Every
target bakes as on its own (its own scratch images, Blender's own margins), plus
one coverage bake with no margin (``COVERAGE``: the texels its faces cover). The
targets are merged one by one off the main thread (``Atlas.merge``): a texel a
target's faces cover always takes that target's value; a texel only a margin
reaches takes the first margin that reaches it, never over another target's face.
What no face and no margin reached is grown from its neighbours up to the margin
(``grow``), then holds the channel's neutral value. Two targets whose faces share
texels are reported (``overlap``): the later one is kept there.

A sum every target folds to the same constant stays that constant (``plan``);
any other becomes one array, a target's constant written over its texels.
"""

import time

import numpy

COVERAGE = "COVERAGE"
HITS = "HITS"   # A lighting step's mask key (HITS, channel): its hits before the margin, for face priority.   # The coverage bake's key: 1 where the target's faces are, with no margin.
FIRST_TILE = 1001


def _is_light(key):
    from . import bake_maps_extra as extra
    return isinstance(key, str) and extra.is_extra(key) and extra.parse(key)[0] == extra.LIGHT


def _tile(number):
    return FIRST_TILE if number is None else number


class Atlas:
    """The merged set. ``constants``: the sums every target folds to one value; ``widths``/``neutral``: each
    array's components and the value of a texel nothing reaches."""

    def __init__(self, stem, channels, tiles, size, margin, constants, widths, neutral):
        self.stem, self.channels, self.tiles = stem, list(channels), list(tiles)
        self.size, self.margin = tuple(size), int(margin)
        self.constants, self.widths, self.neutral = dict(constants), dict(widths), dict(neutral)
        self.sums, self.filled, self.core = {}, {}, {}
        self.overlap, self.targets = {}, []
        self.seconds = 0.0   # Merging and growing, on the merge thread (the receipt's ``merge_s``).

    def describe(self):
        return {"atlas": {"file_stem": self.stem, "targets": len(self.targets) or None}}

    def bytes_needed(self, keys):
        """Bytes the merged arrays hold for ``keys`` (every array key), with their masks. Growing them into the
        margin is a later phase with its own workspace (``bake_maps_facts._atlas_storage``, ``GROW_TEXEL_BYTES``)."""
        texels = self.size[0] * self.size[1] * max(1, len(self.tiles))
        return texels * sum(4 * self.widths.get(key, 3) + 1 for key in keys) + texels

    def _acc(self, key, number, width):
        tiles = self.sums.setdefault(key, {})
        if number not in tiles:
            width = self.widths.get(key, width)
            array = numpy.empty((self.size[1], self.size[0], width), dtype=numpy.float32)
            neutral = self.neutral.get(key, (0.0,) * width)
            array[...] = numpy.asarray((tuple(neutral) + (0.0,) * width)[:width], dtype=numpy.float32)
            tiles[number] = array
            self.filled.setdefault(key, {})[number] = numpy.zeros(array.shape[:2], dtype=bool)
        return self.sums[key][number], self.filled[key][number]

    def merge(self, name, sums, masks, constants):
        """Merge one target: ``sums`` ``{key: [(tile, array)]}`` as its bakes read them, ``masks`` ``{key: [(tile,
        bool array)]}`` the texels each bake wrote (faces and margin), ``constants`` its folded sums."""
        began = time.perf_counter()
        core = {_tile(number): values[..., 0] > 0.5 for number, values in sums.pop(COVERAGE)}
        reached = {}   # tile -> every texel any of its bakes wrote: where its constants go.
        for tiles in masks.values():
            for number, mask in tiles:
                number = _tile(number)
                reached[number] = reached[number] | mask if number in reached else mask.copy()
        taken = sum(int(numpy.count_nonzero(mask & self.core[number])) for number, mask in core.items()
                    if number in self.core)
        covered = sum(int(numpy.count_nonzero(mask)) for mask in core.values())
        if taken:
            self.overlap[name] = round(taken / max(1, covered), 4)
        own = {key: dict((_tile(number), mask) for number, mask in tiles) for key, tiles in masks.items()}
        for key, tiles in sums.items():
            for number, values in tiles:
                number = _tile(number)
                wrote = own.get(key, {}).get(number, core[number])
                # A lighting map's faces take priority only where its own bake covered them (its coverage pass: the
                # rays that hit a source); where they missed it holds the neutral value, never over an earlier
                # target's light (review r3 M1). Overlap is still reported by the faces' UVs (``core``).
                # In high to low the margin also fills texels whose rays missed next to hits (they are outside the
                # writer's mask), so the priority is the hits before the margin (``HITS``), the margin only padding
                # (review r4 M1).
                hits = own.get((HITS, key), {}).get(number, wrote)
                faces = core[number] & hits if _is_light(key) else core[number]
                self._put(key, number, values, wrote, faces)
        for key, value in constants.items():
            if key in self.constants:
                continue   # The same constant on every target: kept as it is.
            for number, mask in core.items():
                self._put(key, number, value, reached.get(number, mask), mask)
        for number, mask in core.items():
            self.core[number] = self.core[number] | mask if number in self.core else mask
        self.targets.append(name)
        self.seconds += time.perf_counter() - began

    def _put(self, key, number, values, wrote, faces):
        width = values.shape[-1] if isinstance(values, numpy.ndarray) else self.widths.get(key, 3)
        acc, filled = self._acc(key, number, width)
        claimed = self.core.get(number)
        take = faces | (wrote & ~filled if claimed is None else wrote & ~filled & ~claimed)
        if isinstance(values, numpy.ndarray):
            acc[take] = values[take][..., :acc.shape[-1]]
        else:
            acc[take] = numpy.asarray((tuple(values) * 2)[:acc.shape[-1]], dtype=numpy.float32)
        filled |= take

    def result(self):
        """``(sums, facts)``: the merged sums for ``bake_maps_write`` (tiles in the set's order) with every array
        grown into its margin, and the overlaps."""
        began = time.perf_counter()
        out = dict(self.constants)
        cache = {}
        labels = self.tiles or [None]
        for key, tiles in self.sums.items():
            merged = []
            for label in labels:
                number = _tile(label)
                if number not in tiles:
                    acc, _filled = self._acc(key, number, self.widths.get(key, 3))
                else:
                    acc = tiles[number]
                filled = self.filled[key][number]
                digest = (number, hash(filled.tobytes()))
                if digest not in cache:
                    cache[digest] = grow(filled, self.margin)
                source = cache[digest]
                if source is not None:
                    flat = acc.reshape(-1, acc.shape[-1])
                    targets, origins = source
                    flat[targets] = flat[origins]
                merged.append((label, acc))
            out[key] = merged
        self.sums, self.filled = {}, {}
        self.seconds += time.perf_counter() - began
        facts = {"targets": list(self.targets), "merge_s": round(self.seconds, 3)}
        if self.overlap:
            facts["overlap"] = dict(self.overlap)
        return out, facts


# Memory of growing into the margin (2.3.0 W-19), beside its result (two int64 arrays of their own per grown texel,
# 16 B, retained exactly: review r36 S1). Workspace: the crop's origin (4 or 8 B a texel) and a bool mask a texel,
# plus the frontier's arrays: at most 4N/5 frontier texels, since each unfilled texel borders at most four filled
# ones; every direction's temporaries are released before the next's (review r37 S1). The one-texel border around
# the crop is counted on its own (GROW_BORDER_BYTES a border texel), since a tile one texel thin has as many border
# texels as tile texels. Measured (measure_atlas_grow.py, tracemalloc, numpy 2.3, Python 3.13; every fill incl. the
# denser-than-checkerboard ones of review r36, tiles one texel thin, and --small tiles where NumPy elides nothing, as
# on Windows): 28.3 B a tile texel at worst (a 1 x 3000 tile of two-on-one-off columns), 23.4 on the one-hole-in-five
# lattice. Counted at 32 a tile texel + 10 a border texel. Applying a result copies the grown texels' components
# (4.81 B each measured, counted at 5).
GROW_TEXEL_BYTES = 32
GROW_APPLY_COMPONENT_BYTES = 5
# The one-texel border around the crop, per border texel (an int64 origin, its edge mask and slack): a crop one
# texel thin has as many border texels as tile texels (review r37 S1), so it is counted on its own.
GROW_BORDER_BYTES = 10


# A tile of 2**31 texels or more indexes its origin in int64 (``grow``): the same accounting gives about 37.6 B a
# tile texel (8N + 33F + 16C at F = 4N/5; review r38 nit 3), counted at 40.
GROW_TEXEL_BYTES_INT64 = 40


def grow_workspace_bytes(height, width):
    """One ``grow`` call's workspace on a ``height`` x ``width`` tile, beside its result (bake_maps_facts)."""
    per_texel = GROW_TEXEL_BYTES if height * width < (1 << 31) else GROW_TEXEL_BYTES_INT64
    return per_texel * height * width + GROW_BORDER_BYTES * (2 * (height + width) + 4)


def grow(filled, margin):
    """Texels outside ``filled`` within ``margin`` steps of it (4-neighbours), each with the filled texel it copies:
    ``(targets, origins)`` flat indices, or None when there are none."""
    if margin <= 0 or not filled.size:
        return None
    row_any = filled.any(axis=1)
    if not row_any.any() or filled.all():
        return None
    height, width = filled.shape
    # The filled bounds by argmax, no index arrays (a thin tile's would be as long as the tile: review r37 S1).
    first_row = int(numpy.argmax(row_any))
    last_row = height - 1 - int(numpy.argmax(row_any[::-1]))
    del row_any
    col_any = filled[first_row:last_row + 1].any(axis=0)
    first_col = int(numpy.argmax(col_any))
    last_col = width - 1 - int(numpy.argmax(col_any[::-1]))
    del col_any
    r0, r1 = max(0, first_row - margin), min(height, last_row + 1 + margin)
    c0, c1 = max(0, first_col - margin), min(width, last_col + 1 + margin)
    crop = filled[r0:r1, c0:c1]
    ch, cw = crop.shape
    idx_dtype = numpy.int32 if filled.size < (1 << 31) else numpy.int64
    # Over the crop with a one-texel border: -1 = unfilled, -2 = originally filled or border (never grown into),
    # >= 0 = grown from that flat source texel index. Texels are flat indices into it (intp: indexing copies nothing),
    # and the border makes every neighbour a fixed offset (review r36 S2: no per-direction row/column arrays).
    stride = cw + 2
    origin = numpy.full((ch + 2, stride), -2, dtype=idx_dtype)
    inner = origin[1:-1, 1:-1]
    inner[~crop] = -1
    flat = origin.reshape(-1)
    unfilled = inner == -1
    edge = numpy.zeros((ch + 2, stride), dtype=bool)
    near = edge[1:-1, 1:-1]
    near[:-1] |= unfilled[1:]
    near[1:] |= unfilled[:-1]
    near[:, :-1] |= unfilled[:, 1:]
    near[:, 1:] |= unfilled[:, :-1]
    near &= crop
    del unfilled, inner
    frontier = numpy.flatnonzero(edge)
    del edge, near
    if not frontier.size:
        return None
    sources = _image_indices(frontier.copy(), stride, r0, c0, width).astype(idx_dtype)
    # Exact 4-neighbour BFS keeping only ``origin`` and the current frontier (no per-step archive or argsort), in the
    # order rows down, up, columns right, left; every temporary is released before the next direction.
    any_grown = False
    for _step in range(margin):
        claimed, claimed_from = [], []
        for offset in (stride, -stride, 1, -1):
            near = fresh = None   # The last direction's, released before this one's are made (review r37 S1).
            near = frontier + offset
            fresh = flat[near] == -1
            if not fresh.any():
                continue
            near = near[fresh]
            source = sources[fresh]
            del fresh
            flat[near] = source
            claimed.append(near)
            claimed_from.append(source)
        near = fresh = source = None
        if not claimed:
            break
        any_grown = True
        frontier = sources = None
        frontier = numpy.concatenate(claimed) if len(claimed) > 1 else claimed[0]
        sources = numpy.concatenate(claimed_from) if len(claimed_from) > 1 else claimed_from[0]
        claimed = claimed_from = None
    del frontier, sources
    if not any_grown:
        return None
    # flatnonzero is row-major, so targets are strictly sorted without argsort. Both arrays own exactly their 8 B a
    # grown texel (a view of a larger buffer would keep it: review r36 S1), built in place (no peak that depends on
    # NumPy eliding temporaries, which it does only on builds with backtrace(), not Windows: review r35 S4).
    grown = numpy.flatnonzero(flat >= 0)
    origins = flat[grown].astype(numpy.int64)
    targets = _image_indices(grown, stride, r0, c0, width)
    return targets, origins


def _image_indices(padded, stride, r0, c0, width):
    """The image's flat indices (int64, an array of its own) of ``padded``, flat indices into a crop at ``(r0, c0)``
    with a one-texel border, rows ``stride`` apart. Consumes ``padded`` (its buffer becomes the columns)."""
    rows = numpy.empty(padded.shape, dtype=numpy.int64)
    numpy.divmod(padded, stride, out=(rows, padded))
    rows += r0 - 1
    rows *= width
    rows += padded
    rows += c0 - 1
    return rows


def union_tiles(plans):
    """The UDIM tiles of every target together: [] when they all lie in the first one."""
    numbers = sorted({_tile(number) for plan in plans for number in (plan.tiles or [None])})
    return [] if numbers == [FIRST_TILE] else numbers


def shared_constants(plans, keys):
    """The sums every plan folds to one and the same constant (kept as constants in the set)."""
    out = {}
    for key in keys:
        values = [plan.constants.get(key) for plan in plans]
        if values[0] is not None and all(value is not None and all(abs(a - b) <= 1e-6 for a, b in zip(value, values[0]))
                                         for value in values):
            out[key] = values[0]
    return out
