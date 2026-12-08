# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Make Editable's read of a scatter system as it renders (doc/angelo/scatter.rst, "Make Editable"; split from
``scatter_realize``, 500-line rule).

``evaluate`` evaluates the system in the viewport with its viewport-only inputs set aside (Proxy off, Viewport
Display full, its modifier and object on) and render culling emulated: **Cull Viewport** takes **Cull Render**'s
binding whole. Renders keep some layers whole (their assets may draw differently there:
``scatter_nodes.RENDER_OPEN_PROPERTY``), so when render culling can apply and such layers exist, a second pass reads
the system unculled and those layers' instances come from it, every other layer's from the culled pass: what the read
returns is what renders. Every input is resolved before anything is written, and everything is put back however it
ends.
"""

import numpy as np

from . import scatter_nodes, scatter_spec, scatter_system


def _resolve(system, names):
    from .scatter_realize import EDITED
    mod = scatter_system.modifier(system)
    out = {}
    for name in names:
        try:
            out[name] = scatter_system._identifier(mod.node_group, name)
        except KeyError:
            raise scatter_spec.refusal(EDITED, code="UNSUPPORTED", system=system.name, what=name) from None
    return out


def _kept_layers(system, mod, ids):
    """The layers renders keep whole while render culling can apply (a camera, and Cull Render on or reading an
    attribute); empty otherwise. Make Editable's checks refused a group without the flags before this runs."""
    cull = getattr(mod.properties.inputs, ids["Cull Render"])
    culls = bool(cull.value) or getattr(cull, "type", "VALUE") != "VALUE"
    if not culls or not scatter_system.get_input(system, "Cull Camera"):   # i18n: an input name
        return set()
    flags = mod.node_group.get(scatter_nodes.RENDER_OPEN_PROPERTY) or []
    return {index for index, kept in enumerate(flags) if kept}


def _merge(culled, whole, kept):
    """The culled read's instances of every layer but ``kept``, and the unculled read's of those."""
    from_culled = ~np.isin(culled["layers"], list(kept))
    from_whole = np.isin(whole["layers"], list(kept))
    pick = lambda found, rows: {"objects": [obj for obj, take in zip(found["objects"], rows) if take],
                                "matrices": found["matrices"][rows], "layers": found["layers"][rows],
                                "index": found["index"][rows]}
    a, b = pick(culled, from_culled), pick(whole, from_whole)
    # One instance numbering for the merged set: each pass numbers its own top-level instances, so the two are
    # renumbered in order, objects flattened from one top-level instance keeping a shared number.
    index = np.concatenate([np.unique(a["index"], return_inverse=True)[1],
                            len(np.unique(a["index"])) + np.unique(b["index"], return_inverse=True)[1]])
    return {"objects": a["objects"] + b["objects"], "matrices": np.concatenate([a["matrices"], b["matrices"]]),
            "layers": np.concatenate([a["layers"], b["layers"]]), "index": index.astype(np.int64)}


def evaluate(context, system):
    """``scatter_realize.instances`` of the system as it renders (module docstring)."""
    from .scatter_realize import VIEW_INPUTS, instances
    from .scatter_rebuild import _holder_state, _set_holder
    ids = _resolve(system, VIEW_INPUTS)
    mod = scatter_system.modifier(system)
    inputs = mod.properties.inputs
    # Each input as held (its value, and whether it reads an attribute and which): one reading an attribute is read
    # by Blender from the attribute, so it is set to a plain value for the read and put back whole after.
    keep = {name: _holder_state(mod, ident) for name, ident in ids.items()}
    kept = _kept_layers(system, mod, ids)
    shown = (mod.show_viewport, system.hide_viewport)

    def read():
        system.update_tag()
        # Shown again for the read: the depsgraph has to take the object back in before it is evaluated (a system
        # hidden by its wind and read twice in a row came back empty from a depsgraph not yet rebuilt).
        context.view_layer.update()
        return instances(system, system.evaluated_get(context.evaluated_depsgraph_get()).evaluated_geometry())
    try:
        mod.show_viewport, system.hide_viewport = True, False
        for name, value in (("Proxy", False), ("Viewport Display", 1.0)):   # i18n: input names
            holder = getattr(inputs, ids[name])
            if "type" in keep[name]:
                holder.type = "VALUE"
            holder.value = value
        _set_holder(mod, ids["Cull Viewport"], keep["Cull Render"])   # Culls as renders do: its binding whole.
        culled = read()
        if not kept:
            return culled
        holder = getattr(inputs, ids["Cull Viewport"])
        if "type" in keep["Cull Viewport"]:
            holder.type = "VALUE"
        holder.value = False   # The layers renders keep whole, read unculled.
        return _merge(culled, read(), kept)
    finally:
        for name, state in keep.items():
            _set_holder(mod, ids[name], state)
        mod.show_viewport, system.hide_viewport = shown
        system.update_tag()
