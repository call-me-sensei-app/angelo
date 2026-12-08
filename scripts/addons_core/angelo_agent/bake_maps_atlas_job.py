# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture-set job's shared set (``atlas``): its plan at admission and its merges off the main thread.

Contract: doc/angelo/long_jobs.rst, "One texture set for several objects". The
runner (``job_bake_maps``) calls ``AtlasJob`` at admission (every target planned
with the same channels and given its coverage bake), after each bake is read
(``read``: the texels it wrote), once a target's bakes are all read (``merge``,
on a thread of its own so the targets merge one after another while the next
bakes run) and at each poll (``pump``), which hands the merged set to the
writing queue once the last target is in. Main thread, except the merges.
"""

from traceback import clear_frames

from . import bake_maps_atlas as atlas
from . import bake_maps_extra as extra
from . import bake_maps_plan, bake_maps_write as write, guard_work
from .bake_maps_spec import CHANNELS, DEFAULT_MARGIN

KEY = "atlas"   # The writing queue's index of the merged set (the targets keep 0..n-1).
WORKSPACE = "atlas_workspace"   # One worker shares this hold across merges and final growth.


def _merge_target(atlas_set, name, sums, masks, constants):
    try:
        atlas_set.merge(name, sums, masks, constants)
    finally:
        # The pool can still hold the completed work item's arguments while the next target bakes.
        sums.clear()
        masks.clear()


class AtlasJob:
    def __init__(self, plans, request, replan):
        """Plan the shared set: ``replan(plan, request)`` plans a target again with the set's channels."""
        union = [channel for channel in CHANNELS if any(channel in plan.channels for plan in plans)]
        union += extra.order([channel for plan in plans for channel in plan.channels])   # Lighting, node maps.
        if any(set(plan.channels) != set(union) for plan in plans):
            asked = dict(request, maps=union)
            plans[:] = [replan(plan, asked) for plan in plans]
        for plan in plans:
            bake_maps_plan.add_coverage(plan)
        from .bake_maps_steps import NEUTRAL, WIDTHS
        keys = {key for plan in plans for key in plan.constants}
        constants = atlas.shared_constants(plans, keys)
        geometry = dict.fromkeys(bake_maps_plan.GEOMETRY, 4)   # Position and normal reads keep coverage in alpha.
        self.plans = plans
        self.set = atlas.Atlas(plans[0].stem if hasattr(plans[0], "stem") else "Atlas", union,
                               atlas.union_tiles(plans), request["resolution"], request.get("margin", DEFAULT_MARGIN),
                               constants, {**WIDTHS, **geometry, **{key: extra.width(key) for key in extra.order(union)}},
                               {**NEUTRAL, **{key: extra.neutral(key) for key in extra.order(union)}})
        # Every sum the set holds as an array: the keys its bakes fill and the constants that differ between targets.
        baked = {key for plan in plans for step in plan.steps
                 for key in (step.key if isinstance(step.key, tuple) else (step.key,))} - {atlas.COVERAGE}
        self.array_keys = baked | (keys - set(constants))
        self.masks = {index: {} for index in range(len(plans))}
        self.pool, self.merging, self.finishing, self.error, self.facts = None, {}, None, None, {}
        self.submitted, self.handed = 0, False

    @property
    def stem(self):
        return self.set.stem

    @property
    def channels(self):
        return self.set.channels

    @property
    def tiles(self):
        return self.set.tiles

    def describe(self):
        return {"atlas": {"file_stem": self.set.stem, "targets": [plan.target.name for plan in self.plans]}}

    def start(self):
        # One merge at a time, in order. In memory only (nothing it does reaches a file), so a quit never waits for it
        # out of the writers' shared budget (guard_work.close_at_exit).
        self.pool = guard_work.Pool(1, "angelo-bake-atlas")

    def read(self, index, run, arrays, writer):
        """Keep a step's pixels and the masks shared by its keys in the target's hold until merge."""
        if arrays:
            self.masks[index].update(dict.fromkeys(arrays, run.masks))
            hits = getattr(run, "hits", None)
            if hits:   # A lighting step's hits before its margin: its faces' priority in the merge (atlas.HITS).
                self.masks[index].update(dict.fromkeys(((atlas.HITS, key) for key in arrays), hits))
            writer.hold_baked(index, write.array_bytes({**arrays, None: run.masks, atlas.HITS: hits or []}))

    def merge(self, index, sums, writer):
        """Target ``index``'s bakes are all read: take ownership of its sums and submit the merge."""
        plan = self.plans[index]
        if not self.submitted:   # The first target: the merged arrays are held from now until they are written.
            writer.hold_for(KEY, self.storage.resident)
        if not self.merging:
            writer.hold_for(WORKSPACE, self.storage.merge)
        masks = self.masks.pop(index, {})
        try:
            self.merging[index] = self.pool.submit(_merge_target, self.set, plan.target.name, sums, masks,
                                                   dict(plan.constants))
        except Exception:
            sums.clear()
            masks.clear()
            writer.release_for(index)
            if not self.merging:
                writer.release_for(WORKSPACE)
            if not self.submitted:
                writer.release_for(KEY)
            raise
        self.submitted += 1

    def pump(self, writer, work):
        """Collect finished merges; once every target is merged, hand the set over (``work(sums, facts)`` makes
        its writing request). True while merges are still running."""
        for index, future in list(self.merging.items()):
            if not future.done():
                continue
            del self.merging[index]
            try:
                future.result()
            except Exception as error:   # Said by the job's finish; nothing is published.
                clear_frames(error.__traceback__)
                self.error = self.error or error
            finally:
                writer.release_for(index)
        if self.merging:
            return True
        if self.finishing is None:
            writer.release_for(WORKSPACE)
            if self.handed or self.error is not None or self.submitted < len(self.plans):
                return False
            # Start growth after collecting every merge, when the input arrays and merge workspace are gone.
            writer.hold_for(WORKSPACE, self.storage.growth)
            try:
                self.finishing = self.pool.submit(self.set.result)
            except Exception as error:
                writer.release_for(WORKSPACE)
                self.error = error
                return False
        if not self.finishing.done():
            return True
        finishing, self.finishing = self.finishing, None
        writer.release_for(WORKSPACE)
        try:
            sums, self.facts = finishing.result()
        except Exception as error:
            clear_frames(error.__traceback__)
            self.error = error
            return False
        self.set.core.clear()   # Growth has dropped the filled masks, and the union's core is no longer needed.
        writer.release_for(KEY)
        writer.hold_for(KEY, write.array_bytes(sums))
        writer.hand_over(KEY, work(sums))
        self.handed = True
        return False

    def close(self):
        if self.pool is not None:
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.pool = None
