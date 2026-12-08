# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A node map's node, read from Blender: its material, node and output socket, and the channel it bakes.

Contract: doc/angelo/long_jobs.rst, "Node maps". ``node_maps`` names a node by
its material's and its own name (the agent and the Bake Maps card see both); the
output is the named one, else the node's first enabled output that is not a
shader. A shader output, a disabled or missing one, a node in a linked material
or a node group's inside is refused with the fix. Read without changing anything.
Main thread only. Model-facing refusals are English.
"""

from typing import NamedTuple

from . import bake_maps_extra as extra, card_identity
from .job_spec import JobRequestError
from .node_generic import find_socket
from .ui_text import list_join, n_

EMITS = "NODE"   # A step's ``emits``: ("NODE", OutputChoice).
OUTPUTS_CHANGED = n_("The node's outputs changed since approval. Review the node maps and start the bake again.")
UNDONE = n_("The scene was undone or redone since this bake was approved. Review the node maps and start the bake "
            "again.")


class OutputChoice(NamedTuple):
    material: str
    node: str
    identifier: str
    socket_type: str
    material_uid: int
    node_identity: int
    group_uid: int | None


def output_choice(material, node, socket):
    """The socket's identity and request names, without holding live RNA references."""
    # A group interface's socket identifiers are scoped to its referenced tree.
    group = getattr(node, "node_tree", None)
    # The node's identifier in its tree (Node.angelo_identifier): a node deleted and replaced by one of the same name
    # and type is another node, where its address may be reused (review r5 S5). The address only in a build
    # without it.
    identity = getattr(node, "angelo_identifier", None)
    return OutputChoice(material.name, node.name, socket.identifier, socket.type, material.session_uid,
                        identity if identity is not None else node.as_pointer(),
                        group.session_uid if group is not None else None)


def _refuse(message, template, *, code="VALIDATION", **fields):
    error = JobRequestError(message, code=code)
    error.template, error.fields = template, fields
    return error


def eligible(node):
    """The outputs of ``node`` a node map can bake: enabled, and a colour, value or vector."""
    return [socket for socket in node.outputs
            if getattr(socket, "enabled", True) and socket.type in extra.NODE_KINDS]


def _material_matches(names):
    """Scan Main once for the requested names, including materials outside the bake's view layer."""
    import bpy

    matches = {name: [] for name in names}
    for material in bpy.data.materials:
        candidates = matches.get(material.name)
        if candidates is not None:
            candidates.append(material)
    return matches


def resolve(item, matches=None):
    """``(material, node, output)`` of one ``node_maps`` item at first admission."""
    name = item["material"]
    candidates = (_material_matches((name,)) if matches is None else matches)[name]
    if not candidates:
        raise _refuse("There is no material named %s; name a material of the objects you bake" % name,
                      n_("Material {material} was not found. Choose a material used by the bake."),
                      material=name)
    if len(candidates) > 1:
        # Library datablock names identify the sources without exposing file paths to the agent.
        libraries = sorted({_library_label(material.library) for material in candidates if material.library is not None})
        if any(material.library is None for material in candidates):
            template = n_("Material {material} is in the current file and in {libraries}. "
                          "Rename the local material and try again.")
        else:
            template = n_("Material {material} is in multiple libraries ({libraries}). "
                          "Choose an editable material with a unique name.")
        raise _refuse(template.format(material=name, libraries=", ".join(libraries)), template,
                      material=name, libraries=list_join(libraries))
    return _resolve_output(candidates[0], item)


def _library_label(library):
    """A library's name for a refusal, with any directory components removed."""
    return library.name.replace("\\", "/").rsplit("/", 1)[-1]


def _resolve_output(material, item):
    """Apply the requested node and socket selection to an already identified material."""
    if material.library is not None or material.node_tree is None or not material.is_editable:
        raise _refuse("The material %s is linked or has no nodes, so its node can't be baked" % material.name,
                      n_("Choose an editable material with nodes. Check {material}."),
                      code="UNSUPPORTED", material=material.name)
    node = material.node_tree.nodes.get(item["node"])
    if node is None:
        raise _refuse("The material %s has no node named %s (a node inside a group: name the group node)"
                      % (material.name, item["node"]),
                      n_("{material} has no node named {node}. For a node inside a group, choose its group node."),
                      material=material.name, node=item["node"])
    usable = eligible(node)
    if "output" in item:
        output = item["output"]
        socket = find_socket(node.outputs, output)
        if socket is not None and socket.identifier != output:
            identifiers = [s.identifier for s in node.outputs if s.name == output and getattr(s, "enabled", True)]
            if len(identifiers) > 1:
                names = ", ".join(identifiers)
                raise _refuse("%s has more than one enabled output named %s; use one of these identifiers: %s"
                              % (node.name, output, names),
                              n_("{node} has multiple outputs named {output}. Choose an identifier from {identifiers}."),
                              node=node.name, output=output, identifiers=names)
        if socket is None:
            # Recognize a disabled display name for the same unavailable-output diagnostic as an identifier.
            socket = next((s for s in node.outputs if s.name == output), None)
        if socket is None:
            raise _refuse("%s has no output named %s; its outputs: %s" % (
                node.name, output, ", ".join(s.name for s in node.outputs) or "none"),
                n_("{node} has no output named {output}."), node=node.name, output=output)
        if socket.type == 'SHADER':
            raise _refuse("%s's %s output is a shader; a node map bakes a colour, value or vector (bake a shader's "
                          "lighting with light_maps)" % (node.name, socket.name),
                          n_("{output} on {node} is a shader output. Use a lighting map to bake its lighting."),
                          node=node.name, output=socket.name)
        if socket not in usable:
            raise _refuse("%s's %s output is not available or not a colour, value or vector" % (node.name, socket.name),
                          n_("Choose an enabled color, value or vector output on {node}."), node=node.name)
        return material, node, socket
    if not usable:
        raise _refuse("%s has no colour, value or vector output to bake (a shader's lighting: light_maps)" % node.name,
                      n_("{node} has no color, value or vector output to bake."), node=node.name)
    return material, node, usable[0]


def _resolved_maps(request, approved):
    items = request.get("node_maps", ())
    if not items:
        return ()
    if approved is None:
        matches = _material_matches(item["material"] for item in items)
        resolved = [resolve(item, matches) for item in items]
    else:
        materials = _bound_materials(approved)
        resolved = []
        for item, (choice, _name) in zip(items, approved, strict=True):
            material = materials.get(choice.material_uid)
            if material is None:
                raise JobRequestError(OUTPUTS_CHANGED, code="STALE_REVISION")
            resolved.append(_resolve_output(material, item))
    try:
        names = extra.node_files(request, [socket.name for _material, _node, socket in resolved])
    except extra.ExtraError as error:
        raise JobRequestError(str(error), code="VALIDATION") from None
    choices = [output_choice(*output) for output in resolved]
    if approved is not None:   # Keep the admitted label in the snapshot. The UID proves its identity.
        choices = [choice._replace(material=old.material) for choice, (old, _name) in zip(choices, approved)]
    return tuple(zip(choices, names))


def check_bindings(request, approved):
    """Bind first admission's names once. At start recheck the output and filename on the admitted material.

    With node maps the binding also holds the session's undo generation (job_ui.undo_generation): Undo restores a
    node tree with its identifier counter, so a node it recreates may carry the approved one's identifier; a binding
    across an Undo or Redo cannot be proven and is refused (2.2.0 bake review r6)."""
    previous = bound_maps(approved) if approved is not None else None
    if previous is not None and len(previous) != len(request.get("node_maps", ())):
        raise JobRequestError(OUTPUTS_CHANGED, code="STALE_REVISION")
    try:
        maps = _resolved_maps(request, previous)
    except (JobRequestError, ReferenceError):
        if approved is None:
            raise
        raise JobRequestError(OUTPUTS_CHANGED, code="STALE_REVISION") from None
    bindings = (maps, _undo_generation()) if maps else ()
    if approved is not None and bindings != approved:
        undone = bool(maps) and bool(approved) and approved[0] == maps
        raise JobRequestError(UNDONE if undone else OUTPUTS_CHANGED, code="STALE_REVISION")
    return bindings


def bound_maps(bindings):
    """The ``(OutputChoice, file name)`` pairs a ``check_bindings`` result holds (none without node maps)."""
    return bindings[0] if bindings else ()


def _bound_materials(maps):
    wanted = {choice.material_uid: choice.material for choice, _name in maps}
    return card_identity.lookup("materials", wanted) if wanted else {}


def bound_output(material, choice):
    """The admitted node and socket, or a stale refusal if the material's tree changed."""
    tree = material.node_tree if material is not None else None
    node = tree.nodes.get(choice.node) if tree is not None else None
    socket = next((out for out in eligible(node) if out.identifier == choice.identifier), None) if node else None
    if socket is None or output_choice(material, node, socket)._replace(material=choice.material) != choice:
        raise JobRequestError(OUTPUTS_CHANGED, code="STALE_REVISION")
    return node, socket


def describe(bindings, *, receipt=False):
    """Approval labels from the bound outputs, or a receipt carrying UIDs and their display labels."""
    maps = bound_maps(bindings)
    materials = _bound_materials(maps)
    items = []
    for choice, name in maps:
        material = materials.get(choice.material_uid)
        item = {"name": name, "material": material.name if material is not None else choice.material,
                "node": choice.node, "output_identifier": choice.identifier}
        if receipt:
            item["material_uid"] = choice.material_uid
        else:
            node, socket = bound_output(material, choice)
            item["output"] = socket.name
            alternatives = sorted({out.name for out in node.outputs
                                   if out.identifier != choice.identifier and getattr(out, "enabled", True)})
            if alternatives:
                item["other_outputs"] = alternatives
        items.append(item)
    return items


def _undo_generation():
    try:
        from . import job_ui
        return job_ui.undo_generation()
    except (ImportError, AttributeError):
        return 0


def planned(bindings, materials, shared=False):
    """``[(channel, emits)]`` for the admitted materials read here (all maps for a shared set)."""
    maps = bound_maps(bindings)
    if not maps:
        return []
    read = {material.session_uid for material in materials}
    return [(extra.node_channel(extra.NODE_KINDS[choice.socket_type], name), (EMITS, choice))
            for choice, name in maps if shared or choice.material_uid in read]


def check_read(bindings, plans, *, rechecking=False):
    """Every node map's material is read by some target's bake (else it would bake nothing)."""
    maps = bound_maps(bindings)
    if not maps:
        return
    read = {material.session_uid for plan in plans for material in plan.graph_materials}
    for choice, name in maps:
        if choice.material_uid not in read:
            raise _refuse("None of the objects to bake reads the material %s (node map %s); name a material they use"
                          % (choice.material, name),
                          n_("The bake does not read {material}. Choose a material used by the bake."),
                          code="STALE_REVISION" if rechecking else "VALIDATION", material=choice.material)
