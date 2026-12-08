# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a scene's Camera Look wrote, so reapplying and Take Off undo exactly that and nothing else
(doc/angelo/camera_look.rst, "What the look owns").

Every look on a scene has a token (``look_system``'s ``state["owner"]``) and records the datablocks it wrote to by
identity (``ident``: the session's ``session_uid``, which Undo keeps and a copy never gets, and after a reopen the
name). Each setting it writes is kept with the value before and the exact value read back (``write``) and goes back
only while it still reads that value (``restore``). Each driver and node group it makes is fingerprinted when made
(``fingerprint``, ``tree_print``); one the person changed since, in any stored setting, is theirs. Wherever the
evidence is incomplete the piece is left as it is: Take Off may leave a look's piece behind, never take a person's.
"""

import json
import re
import uuid

import bpy

from . import look_autofocus_anim, look_spec
from .look_scan import _scanned, driver_reads, drivers_text, one_scan  # noqa: F401  (one_scan: look_system)

OWNER = "angelo_look_owner"     # Camera data property: {token: True} for each scene's look holding its settings.
BASE_LENS = "angelo_look_lens"  # Camera data property: the focal length breathing scales.
LENS_DRIVER = "angelo_look_lens_driver"   # Camera data property: JSON {"look": token, "print": fingerprint}.
WRITES = "angelo_look_writes"   # Camera data property: the exact text of the writes ledger (its corroborating copy).
MARK_TYPES = {BASE_LENS: float, LENS_DRIVER: str, WRITES: str}   # The type the look writes at each key.
# This loaded file in this Blender session: a recorded session_uid means something only within it. Undo keeps
# session_uids; loading a file (reopening this one too) assigns new ones, so ``new_run`` runs on every load.
RUN = uuid.uuid4().hex


@bpy.app.handlers.persistent
def new_run(*_args):
    global RUN
    RUN = uuid.uuid4().hex


def install():
    """Renew ``RUN`` on every file load (idempotent, by identity). It runs when this module is imported, so the
    records stay right in any session whether or not the add-on is registered, and again from ``look_ui.register``;
    adding it renews ``RUN`` too, since a file may have been loaded while it was off."""
    if new_run not in bpy.app.handlers.load_post:
        new_run()
        bpy.app.handlers.load_post.append(new_run)


def uninstall():
    """Remove ``new_run`` (by identity; idempotent): ``look_ui.unregister``."""
    while new_run in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(new_run)


install()


def new_token():
    return uuid.uuid4().hex


# -- identity ----------------------------------------------------------------------------------------------------
def ident(block):
    """A datablock's identity for the record: exact within this session, by name after a reopen."""
    return {"name": block.name, "uid": block.session_uid, "run": RUN}


def is_block(block, record):
    """Whether ``block`` is the datablock ``record`` (``ident``) names."""
    if block is None or not record:
        return False
    if record.get("run") == RUN:
        return block.session_uid == record.get("uid")
    return block.name == record.get("name")


def resolve(blocks, record):
    """The datablock in ``blocks`` that ``record`` names, or None."""
    if not record:
        return None
    if record.get("run") == RUN:
        return next((block for block in blocks if block.session_uid == record.get("uid")), None)
    return blocks.get(record.get("name") or "")


# -- fingerprints ------------------------------------------------------------------------------------------------
def _id_of(found, roles):
    """A driver target's ID: by its role (``roles``: role -> datablock, the look's own camera pieces) when it is one,
    else by identity."""
    if found is None:
        return None
    for role, block in roles.items():
        if block is not None and found == block:
            return role
    return {"type": type(found).__name__, **ident(found)}


def _target(target, roles):
    return {"id_type": target.id_type, "id": _id_of(target.id, roles), "path": target.data_path,
            "bone": target.bone_target, "transform": target.transform_type, "space": target.transform_space,
            "rotation": target.rotation_mode, "context": getattr(target, "context_property", None),
            "fallback": [getattr(target, "use_fallback_value", None), getattr(target, "fallback_value", None)]}


def _rna_values(struct, skip=()):
    """A struct's stored settings (numbers, flags, enums, strings, vectors): what an edit in the UI changes."""
    found = {}
    for prop in struct.bl_rna.properties:
        name = prop.identifier
        if name in skip or name == "rna_type" or prop.is_readonly or prop.type in {"POINTER", "COLLECTION"}:
            continue
        value = getattr(struct, name)
        found[name] = list(value) if hasattr(value, "__len__") and not isinstance(value, str) else value
    return found


def _point(point):
    return [list(point.co), point.interpolation, point.easing, point.handle_left_type, point.handle_right_type,
            list(point.handle_left), list(point.handle_right), point.amplitude, point.back, point.period, point.type]


def fingerprint(curve, roles):
    """A driver F-curve's whole stored definition: driver, variables and targets, keys with their interpolation and
    handles, modifiers with their settings, the curve's own settings. Targets on the look's camera pieces
    (``roles``) by role, others by identity."""
    driver = curve.driver
    return json.loads(json.dumps({
        "driver": {"type": driver.type, "expression": driver.expression, "self": driver.use_self},
        "variables": [{"name": var.name, "type": var.type, "targets": [_target(t, roles) for t in var.targets]}
                      for var in driver.variables],
        "keys": [_point(point) for point in curve.keyframe_points],
        "modifiers": [_rna_values(modifier) for modifier in curve.modifiers],
        "curve": _rna_values(curve, skip={"data_path", "array_index", "select", "hide", "group"})},
        default=str))


def _canon(found, same_run):
    """A print with each recorded identity reduced to what can be compared: the session_uid within the loaded file
    it was recorded in, else the name."""
    if isinstance(found, dict):
        if set(found) >= {"name", "uid", "run"}:
            return ("uid", found["uid"]) if same_run else ("name", found["name"])
        return {key: _canon(value, same_run) for key, value in found.items()}
    if isinstance(found, list):
        return [_canon(value, same_run) for value in found]
    return found


def _runs(found):
    if isinstance(found, dict):
        if set(found) >= {"name", "uid", "run"}:
            return {found["run"]}
        return set().union(*(_runs(value) for value in found.values())) if found else set()
    if isinstance(found, list):
        return set().union(*(_runs(value) for value in found)) if found else set()
    return set()


def same_print(then, now):
    """Whether two prints are the same, identities compared by session_uid when ``then`` was recorded in this loaded
    file, by name when it was recorded before a reload."""
    same_run = _runs(then) <= {RUN}
    return _canon(then, same_run) == _canon(now, same_run)


def matches(recorded, curve, roles):
    """Whether ``curve`` is still the driver ``recorded`` was. A role whose datablock is gone (the look's camera was
    deleted) reads as an empty target now, which is no change of the person's."""
    now = fingerprint(curve, roles)
    for var_then, var_now in zip((recorded or {}).get("variables", ()), now.get("variables", ())):
        for target_then, target_now in zip(var_then["targets"], var_now["targets"]):
            if isinstance(target_then["id"], str) and roles.get(target_then["id"]) is None \
                    and target_now["id"] is None:
                target_now["id"] = target_then["id"]
    return same_print(recorded, now)


def _props(block):
    """A datablock's or node's custom properties the person may have added (the look's own mark aside)."""
    found = {}
    for key in block.keys():
        if key == "angelo_look":   # look_nodes.MARK
            continue
        value = block[key]
        found[key] = value.to_dict() if hasattr(value, "to_dict") else (
            list(value) if hasattr(value, "__len__") and not isinstance(value, str) else value)
    return json.loads(json.dumps(found, default=str))


def tree_print(tree):
    """A node group's whole stored content: interface, nodes with their settings and unlinked inputs, links, and
    whether it is keyed. The look's own group is the look's only while this is unchanged."""
    def socket_value(socket):
        value = getattr(socket, "default_value", None)
        return list(value) if hasattr(value, "__len__") and not isinstance(value, str) else value
    nodes = {}
    for node in tree.nodes:
        nodes[node.name] = {"type": node.bl_idname, "settings": _rna_values(node, skip={"location", "select",
                                                                                         "name"}),
                            "inputs": [[s.identifier, socket_value(s)] for s in node.inputs if not s.is_linked],
                            "props": _props(node),
                            "tree": node.node_tree.name if getattr(node, "node_tree", None) else None,
                            "scene": node.scene.name if getattr(node, "scene", None) else None}
    links = sorted([link.from_node.name, link.from_socket.identifier, link.to_node.name, link.to_socket.identifier,
                    link.is_muted] for link in tree.links)
    items = [[item.item_type, _rna_values(item, skip={"select"})] for item in tree.interface.items_tree]
    items.append(["tree", _rna_values(tree, skip={"name"}), _props(tree)])   # Its own settings and properties.
    animation = tree.animation_data
    drivers = [fingerprint(curve, {}) for curve in animation.drivers] if animation is not None else []
    return json.loads(json.dumps({"nodes": nodes, "links": links, "interface": items, "drivers": drivers,
                                  "animated": animation is not None and (animation.action is not None
                                                                         or len(animation.nla_tracks) > 0)},
                                 default=str))


# -- the camera data the look holds ------------------------------------------------------------------------------
def own(data, token):
    """Mark camera data ``data`` with this camera application's ``token``. The caller refused an occupied non-group
    value and an edited entry first."""
    if OWNER not in data:
        data[OWNER] = {}
    data[OWNER][token] = True


def entry_edited(data, token):
    """Whether the entry at ``token`` holds something other than the ``True`` the look writes (the person's)."""
    tokens = _tokens(data)
    return tokens is not None and token in tokens and not _written(tokens[token])


def owner_occupied(data):
    """Whether ``OWNER`` on camera data ``data`` holds something other than the look's group (the person's value)."""
    return OWNER in data and _tokens(data) is None


def _tokens(data):
    """The look's ownership group on camera data ``data``, or None when the property holds anything else."""
    tokens = data.get(OWNER)
    return tokens if hasattr(tokens, "keys") and hasattr(tokens, "to_dict") else None


def disown(data, token):
    """Remove the look's own entry (still holding the ``True`` the look wrote; an edited one is the person's). The
    group property stays: its other contents and flags are not the look's to judge."""
    tokens = _tokens(data)
    if reads_marks(data) or tokens is None or token not in tokens or not _written(tokens[token]):
        return
    del tokens[token]   # The group property itself stays (an empty one is a harmless leftover; its flags are not ours).


def holders(data):
    """The looks holding camera data ``data``: entries still holding the ``True`` a look wrote."""
    tokens = _tokens(data)
    return [key for key in tokens.keys() if _written(tokens[key])] if tokens is not None else []


def _written(value):
    """The value ``own`` writes: the Boolean ``True`` (an integer there is the person's)."""
    return value is True


# -- the breathing driver ----------------------------------------------------------------------------------------
def _lens_curve(data):
    animation = data.animation_data
    return animation.drivers.find("lens") if animation is not None else None


def _legacy_breathing(curve, data, camera, state):
    """A breathing driver from a look 2.2.0 saved: exactly ``look_spec.breathing_expression`` for ``BASE_LENS`` and
    the record's coefficient (any unit), and in every other stored setting exactly the driver 2.2.0 made (compared
    with one made now the same way on a scratch camera: Blender's own mapping keys and handles, no modifier, its one
    variable reading this camera's focus distance). Anything else is the person's."""
    driver = curve.driver
    if driver.type != "SCRIPTED" or len(driver.variables) != 1 or camera is None:
        return False
    var = driver.variables[0]
    if var.name != look_spec.FOCUS_VARIABLE or var.type != "SINGLE_PROP":
        return False   # A focus-object distance cannot be told from one retargeted since: it stays.
    number = r"(?:\(-[0-9.]+\)|[0-9.]+)"
    focal, k = re.escape(look_spec._decimal(data[BASE_LENS])), re.escape(look_spec._decimal(state["breathing"]))
    fields = (focal, k, focal, re.escape(look_spec.FOCUS_VARIABLE), number, focal, "")
    pattern = "".join(re.escape(piece) + field for piece, field in zip(look_spec.BREATHING_FORM.split("%s"), fields))
    if re.fullmatch(pattern, driver.expression) is None:
        return False
    scratch = bpy.data.cameras.new("Angelo Look Reference")
    try:
        made = scratch.driver_add("lens")
        made.driver.type = "SCRIPTED"
        ref = made.driver.variables.new()
        ref.name, ref.type = look_spec.FOCUS_VARIABLE, "SINGLE_PROP"
        ref.targets[0].id_type, ref.targets[0].id, ref.targets[0].data_path = "CAMERA", scratch, "dof.focus_distance"
        made.driver.expression = driver.expression
        return same_print(fingerprint(made, breathing_roles(scratch, camera)),
                          fingerprint(curve, breathing_roles(data, camera)))
    finally:
        bpy.data.cameras.remove(scratch)


def breathing_roles(data, camera):
    """The look's camera pieces a driver target is compared by role: its camera data and the camera object it was
    applied through. Any other target (a focus object) by identity: renamed within the loaded file, still the same."""
    return {"@data": data, "@camera": camera}


def owned_breathing(data, camera, state):
    """The focal-length driver of camera data ``data`` that the applied look ``state`` made, unchanged since; else
    None (no look, another look, or a driver of the person's)."""
    curve = _lens_curve(data)
    if curve is None or BASE_LENS not in data or not state or not (pristine(data, BASE_LENS)
                                                                    and pristine(data, LENS_DRIVER)):
        return None   # Marks carrying the person's metadata are theirs, and so is the driver they go with.
    if LENS_DRIVER in data:
        record = lens_record(data)
        if record is None or record.get("look") != state.get("owner") or data[LENS_DRIVER] != state.get("lens_record") \
                or not _same_base(data, record):
            return None   # Another look's, or its focal-length mark was changed since: the person's.
        return curve if matches(record.get("print"), curve, breathing_roles(data, camera)) else None
    if state.get("owner") or not state.get("breathing"):   # Legacy only for an applied legacy look that breathed.
        return None
    return curve if _legacy_breathing(curve, data, camera, state) else None


_DEFAULT_META = {}


def _default_meta(value):
    """The property metadata Blender gives a fresh custom property holding a value of ``value``'s type."""
    kind = type(value)
    if kind not in _DEFAULT_META:
        scratch = bpy.data.cameras.new("Angelo Look Reference")
        try:
            scratch["probe"] = kind()
            _DEFAULT_META[kind] = scratch.id_properties_ui("probe").as_dict()
        finally:
            bpy.data.cameras.remove(scratch)
    return _DEFAULT_META[kind]


def pristine(data, key):
    """Whether the look's mark at ``key`` still carries only what a fresh property has: no description, range or other
    metadata, and not made library-overridable (any of these is the person's edit: the mark stays theirs)."""
    if key not in data:
        return True
    value = data[key]
    if type(value) is not MARK_TYPES.get(key, type(value)) or data.is_property_overridable_library('["%s"]' % key):
        return False   # Another type (the person's), or made library-overridable.
    try:
        meta = data.id_properties_ui(key).as_dict()
    except TypeError:   # A group: no metadata of its own.
        return True
    return dict(meta) == dict(_default_meta(value))   # Every field, the Default too.


def _same_base(data, record):
    """Whether the focal-length mark is still exactly the float the look wrote (an integer of the same value, or any
    other value, is the person's)."""
    value = data.get(BASE_LENS)
    return type(value) is float and value == record.get("base")


def lens_record(data):
    """The look's own breathing record on camera data ``data`` ({"look", "print", "base"}), or None when the property
    is missing or holds anything else (a value of the person's at that key is theirs)."""
    try:
        record = json.loads(data.get(LENS_DRIVER) or "")
    except (TypeError, ValueError):
        return None
    complete = isinstance(record, dict) and isinstance(record.get("look"), str) \
        and isinstance(record.get("print"), dict) and isinstance(record.get("base"), (int, float)) \
        and not isinstance(record.get("base"), bool)
    return record if complete else None   # Only a whole record the look wrote; anything else is the person's.


def mark_breathing(data, camera, curve, token, camera_token):
    """Write the look's breathing record on the camera data; returns it (the scene's ledger keeps this exact text)."""
    data[LENS_DRIVER] = json.dumps({"look": token, "print": fingerprint(curve, breathing_roles(data, camera)),
                                    "base": data[BASE_LENS], "camera": camera_token})
    return data[LENS_DRIVER]


def remove_breathing(data, camera, state):
    """Take off the applied look's own breathing driver and put the focal length back; a driver or keys of the
    person's stay. The look's marks go when they are this look's."""
    curve = owned_breathing(data, camera, state)
    if curve is not None:
        data.animation_data.drivers.remove(curve)
        data.lens = data[BASE_LENS]
    if LENS_DRIVER not in data:
        mine = BASE_LENS in data and bool(state) and not state.get("owner") and bool(state.get("breathing"))
    else:
        record = lens_record(data)   # Only the very record this look wrote (the ledger keeps a copy) is its own.
        mine = record is not None and bool(state.get("owner")) and record.get("look") == state["owner"] \
            and data[LENS_DRIVER] == state.get("lens_record") \
            and _same_base(data, record)
    if curve is None and _lens_curve(data) is not None:
        mine = False   # A focal-length driver of the person's is there; it may read these marks: they stay.
    if (curve is not None or mine) and not reads_marks(data):   # Anything of theirs reading them keeps them.
        for key in (BASE_LENS, LENS_DRIVER):
            if key in data and pristine(data, key):   # (WRITES goes with the settings: ``drop_writes``.)
                del data[key]   # One carrying metadata of the person's (a description, an override flag) stays.


MARKS = "angelo_look"   # Every custom property the look writes starts so (look_nodes.MARK, OWNER, BASE_LENS, ...).


def reads_marks(data=None):
    """Whether anything may read or animate a custom property of the look's: a driver variable or expression anywhere
    naming one (through any target and path), any driver reading through ``self`` or running a Python expression
    (either can reach any property: a live read cannot be ruled out), or keys on those properties of camera data
    ``data`` and its objects. Then no mark of the look's is removed, a token included."""
    if any(MARKS in path for _block, path in driver_reads()):
        return True
    for block, text in drivers_text():
        if MARKS in text or text.endswith("\nself"):   # A self or Python driver anywhere may read any of them.
            return True
    return any(MARKS in path for kind, _block, path in _scanned() if kind == "path")


def adoptable(data):
    """The look's own marks left on camera data ``data`` by an earlier Take Off (kept for a possible reader) that a new
    Apply may take back and rewrite: each still exactly as a look left it (its type, no metadata of the person's),
    naming a camera application whose entry the camera still holds as the look wrote it, and named by no driver.
    The lens marks only with no focal-length driver left (one there is the person's, or a look's still on)."""
    tokens = set(holders(data))
    found = set()
    if WRITES in data and type(data[WRITES]) is str and pristine(data, WRITES) and not reads_key(data, WRITES):
        try:
            copy = json.loads(data[WRITES])
        except ValueError:
            copy = None
        if isinstance(copy, dict) and copy.get("camera") in tokens and isinstance(copy.get("writes"), dict):
            found.add(WRITES)
    record = lens_record(data) if LENS_DRIVER in data else None
    if record is not None and _lens_curve(data) is None and record.get("camera") in tokens \
            and _same_base(data, record) and all(pristine(data, k) and not reads_key(data, k)
                                                  for k in (BASE_LENS, LENS_DRIVER)):
        found |= {BASE_LENS, LENS_DRIVER}
    return found


def reads_key(data, key):
    """Whether a driver may read the mark ``key`` of camera data ``data`` before the look rewrites it: a variable
    path, expression or channel naming it anywhere, or a driver on that camera data or an object using it that reads
    through ``self`` or runs a Python expression."""
    owners = {data} | {o for o in bpy.data.objects if o.data == data}
    return names_key(key) or any(block in owners and text.endswith("\nself") for block, text in drivers_text())


def names_key(key):
    """Whether any driver variable path, driver expression or path, or animation channel in the file names ``key``
    literally (a reader that computes the name at run time is a stated limit, doc/angelo/camera_look.rst)."""
    if any(key in path for _block, path in driver_reads()):
        return True
    if any(key in text for _block, text in drivers_text()):
        return True
    return any(key in path for kind, _block, path in _scanned() if kind == "path")


def foreign_lens(camera, state, look_object=None):
    """Whether keys or a driver other than the applied look's own breathing driver can set ``camera``'s focal length
    (``look_autofocus_anim``'s text rule over every action, strip and driver of the camera data and its objects). The
    look's driver is compared as made, on the camera object it was applied through (``look_object``)."""
    own_driver = 1 if owned_breathing(camera.data, look_object or camera, state) is not None else 0
    return look_autofocus_anim.count_naming(camera, "lens") > own_driver
