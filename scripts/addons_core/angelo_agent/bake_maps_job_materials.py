# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture set's baked materials, split from ``job_bake_maps`` (500-line rule): one per target (one for a shared
set), reading the published files, and each target bound to it for Angelo's exports (doc/angelo/long_jobs.rst,
"Baked material"). Main thread only."""

from . import bake_maps_material, export_baked
from .bake_maps_spec import MATERIAL_CHANNELS
from .bake_maps_text import NO_MATERIAL_CHANNELS


def made(runner, results):
    """A baked material per target, reading the published files, and the target bound to it (best effort: the
    maps are already safe). ``runner.material_uids``: each one's session id, in the same order (None where none was
    made), so the bake check and the card's Use Baked Material hold them by identity, never by name."""
    made, runner.material_uids = [], []
    for plans, entries, target_facts in runner._written(results):
        # A shared set's one material reads the UV map all its targets name alike (else each one's active map).
        layers = {plan.target.data.uv_layers.active.name if plan.target.data.uv_layers.active else None
                  for plan in plans}
        channels = plans[0].channels if runner.atlas is None else runner.atlas.channels
        if not set(channels).intersection(MATERIAL_CHANNELS):
            # Skipped, not failed: a fixed reason the agent may read (job_store.context_entry).
            made += [{"target": plan.target.name, "error": NO_MATERIAL_CHANNELS, "skipped": True} for plan in plans]
            runner.material_uids += [None] * len(plans)
            continue
        try:
            material = bake_maps_material.create(plans[0].stem if runner.atlas is not None else plans[0].target.name,
                                                 entries, runner.published, runner.request, channels, target_facts,
                                                 layers.pop() if len(layers) == 1 else None)
        except (RuntimeError, ReferenceError, KeyError) as error:
            made += [{"target": plan.target.name, "error": str(error)[:200]} for plan in plans]
            runner.material_uids += [None] * len(plans)
            continue
        for plan in plans:
            index = runner.plans.index(plan)
            try:
                full, own = runner.digests.get(index, ("", ""))
                export_baked.bind(plan.target, material, full, runner.request["packing"], plan.sources, plan.cage,
                                  "AO" in plan.channels, own)
                made.append(material.name)
                runner.material_uids.append(material.session_uid)
            except (RuntimeError, ReferenceError, KeyError) as error:
                made.append({"target": plan.target.name, "error": str(error)[:200]})
                runner.material_uids.append(None)
    return made
