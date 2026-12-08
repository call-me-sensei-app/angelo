# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A camera's lens and film look applied to a scene and taken off again (doc/angelo/camera_look.rst).

``apply`` builds the look's node group (``look_nodes``), puts it before the scene's compositing output, drives its
Focal Length, Sensor Width and Frame inputs from the camera and the scene (simple expressions: no Python needed),
sets the camera's bokeh and, when asked, focus breathing (a driver on the focal length; the original is kept), and the
film's white balance through colour management. What it did is kept on the scene (``STATE``), so ``clear`` undoes
exactly that.

The look removes, replaces and puts back only what it wrote itself (``look_owned``): its own node, group and drivers,
recognised by the look's token and the fingerprint recorded when it made them, never by a name or data path alone;
and each setting it wrote, only while the look's value still holds. A person's own driver, keys or nodes stay:
breathing refuses over their lens animation, a look node carrying their animation is left to them, a camera or
compositor another scene's look holds is refused, and Take Off with no look on changes nothing.
"""

import json

import bpy

from . import live_windows, look_autofocus_anim, look_nodes, look_owned, look_owned_nodes, look_spec, look_writes

ident, is_block, resolve = look_owned.ident, look_owned.is_block, look_owned.resolve

STATE = "angelo_look"          # Scene property: the applied look and what it wrote, as JSON.
BASE_LENS = look_owned.BASE_LENS
LENS_DRIVER = look_owned.LENS_DRIVER
OWNER = look_owned.OWNER
WHITE_DEFAULT = (6500.0, 10.0)  # Blender's own white balance: no change.


class LookError(look_spec.LookError):
    pass


def _refuse(message):
    return LookError(message, code="VALIDATION")


def sensor_width(camera, scene):
    """The sensor's width across the frame (the fit Blender uses), in millimetres."""
    width = scene.render.resolution_x * scene.render.pixel_aspect_x
    height = scene.render.resolution_y * scene.render.pixel_aspect_y
    fit = camera.sensor_fit
    if fit == "AUTO":
        fit = "HORIZONTAL" if width >= height else "VERTICAL"
    if fit == "VERTICAL":
        return camera.sensor_height * width / height
    return camera.sensor_width


def _drive(socket, expression, variables):
    curve = socket.driver_add("default_value")
    driver = curve.driver
    driver.type = "SCRIPTED"
    for name, id_type, target, path in variables:
        var = driver.variables.new()
        var.name, var.type = name, "SINGLE_PROP"
        var.targets[0].id_type, var.targets[0].id, var.targets[0].data_path = id_type, target, path
    driver.expression = expression
    return driver


def _drive_node(scene, group, node, camera):
    """Drive the look node's Focal Length, Sensor Width and Frame inputs from the camera and the scene; returns their
    fingerprints."""
    _drive(node.inputs["Focal Length"], "lens", [("lens", "CAMERA", camera.data, "lens")])
    if camera.data.sensor_fit == "VERTICAL" or (camera.data.sensor_fit == "AUTO"
                                                 and scene.render.resolution_y > scene.render.resolution_x):
        node.inputs["Sensor Width"].default_value = sensor_width(camera.data, scene)   # Fixed for this frame size.
    else:
        _drive(node.inputs["Sensor Width"], "sensor", [("sensor", "CAMERA", camera.data, "sensor_width")])
    _drive(node.inputs["Frame"], "frame", [])
    group.update_tag()
    return look_owned_nodes.record_inputs(group, node, camera.data, camera)


def _raw(scene):
    """The scene's look record text, or None: no record, or a value at the key that is not one the look wrote (another
    type, a None pointer, text that is no record, or a description or other metadata added): the person's."""
    if STATE not in scene:
        return None
    value = scene[STATE]
    if type(value) is not str or not look_owned.pristine(scene, STATE):
        return None
    try:
        return value if isinstance(json.loads(value), dict) else None
    except ValueError:
        return None


def _occupied(scene):
    """Whether the scene's record key holds the person's value (see ``_raw``): Apply leaves it and refuses."""
    return STATE in scene and _raw(scene) is None


def state_of(scene):
    """The scene's applied look record ({} with no look on, or none that can be shown to be this scene's). Within the
    loaded file it was recorded in, the record names its scene by session_uid (a scene Blender copied with it, by
    Copy Settings or a full copy, is not it). After a reload, only while no other scene carries the same look (names
    can be swapped: two carriers are ambiguous, neither is a look anyone may take off); a 2.2.0 record the same."""
    raw = _raw(scene)
    if raw is None:
        return {}
    state = json.loads(raw)
    recorded = state.get("scene")
    if isinstance(recorded, dict) and recorded.get("run") == look_owned.RUN:
        return state if scene.session_uid == recorded.get("uid") else {}
    for other in bpy.data.scenes:
        other_raw = _raw(other) if other != scene else None
        if other_raw is None:
            continue
        if other_raw == raw or (state.get("owner") and json.loads(other_raw).get("owner") == state["owner"]):
            return {}
    return state


def _look_camera(scene, state, supplied):
    """The camera data and object whose settings Take Off may put back, or (None, None). Within the loaded file the
    look was recorded in: its own camera, proven by session_uid (and still carrying its token), wherever the card was
    opened. Otherwise only the camera Take Off was given (``supplied``), as before this fix, and only when it is the
    look's: after a reload the one camera data carrying the token; for a 2.2.0 look the camera object of the recorded
    name in this scene."""
    if not state:
        return None, None
    token = state.get("camera_token") or state.get("owner")   # The camera's own evidence (one per application).
    if isinstance(state.get("camera_data"), dict):
        if state["camera_data"].get("run") == look_owned.RUN:
            data = resolve(bpy.data.cameras, state["camera_data"])
            data = data if data is not None and token in look_owned.holders(data) else None
            return data, resolve(bpy.data.objects, state.get("camera_object"))
        if supplied is None or supplied.type != "CAMERA":
            return None, None
        holding = [d for d in bpy.data.cameras if token in look_owned.holders(d)]   # A renamed camera is still it;
        return (supplied.data, supplied) if holding == [supplied.data] else (None, None)   # two holders: ambiguous.
    if supplied is None or supplied.type != "CAMERA" or supplied.name != state.get("camera") \
            or scene.objects.get(supplied.name) != supplied:
        return None, None
    return supplied.data, supplied


def _legacy_camera(scene, state):
    """A 2.2.0 look's camera data by its recorded name: only to refuse a write to it, never to write."""
    named = bpy.data.objects.get(state.get("camera") or "")
    return named.data if named is not None and named.type == "CAMERA" else None


def _look_group(scene, state):
    """The scene's active compositing group, when it is the one the look's node went into (``look_nodes.record_tree``;
    a 2.2.0 look's: the active one). Take Off never reaches into another group, as before this fix."""
    return look_nodes.record_tree(scene, state.get("node"), state.get("owner"))


def _other_looks(scene):
    """What the looks applied in the other scenes hold: their tokens, camera data and compositing groups."""
    tokens, cameras, groups = set(), [], []
    for other in bpy.data.scenes:
        state = state_of(other) if other != scene else {}
        if not state:
            continue
        tokens.add(state.get("owner"))
        ctoken = state.get("camera_token") or state.get("owner")
        tokens.add(ctoken)
        data = _look_camera(other, state, None)[0] if state.get("owner") else _legacy_camera(other, state)
        holding = [d for d in bpy.data.cameras if ctoken and ctoken in look_owned.holders(d)]
        cameras.extend(holding if state.get("owner") else [])
        cameras.append(data)
        groups.append(_look_group(other, state))
    return tokens - {None}, [c for c in cameras if c is not None], [g for g in groups if g is not None]


def _breathing(scene, camera, amount, state, token, look_object, camera_token):
    data = camera.data
    look_owned.remove_breathing(data, look_object or camera, state)   # Compared as the look made it.
    if not amount:
        return None
    data[BASE_LENS] = data.lens
    unit = scene.unit_settings.scale_length * 1000.0 if scene.unit_settings.system != "NONE" else 1000.0
    curve = data.driver_add("lens")
    driver = curve.driver
    driver.type = "SCRIPTED"
    var = driver.variables.new()
    var.name = look_spec.FOCUS_VARIABLE
    if data.dof.focus_object is not None:
        var.type = "LOC_DIFF"   # The distance to the focus object, as Blender focuses on it.
        var.targets[0].id, var.targets[1].id = camera, data.dof.focus_object
    else:
        var.type = "SINGLE_PROP"
        var.targets[0].id_type, var.targets[0].id, var.targets[0].data_path = "CAMERA", data, "dof.focus_distance"
    driver.expression = look_spec.breathing_expression(data[BASE_LENS], amount, unit)
    return look_owned.mark_breathing(data, camera, curve, token, camera_token)


def legacy_writes(state):
    """The writes of a look 2.2.0 saved: its preset's bokeh over the snapshot it kept (``aperture``), and white
    balance over the snapshot only for a film that set one (``white_balance``). Overrides it was given are unknown, so
    those fields stay as they are."""
    writes = {}
    preset = look_spec.PRESETS.get(state.get("preset"), {})
    for index, key in enumerate(("aperture_blades", "aperture_rotation", "aperture_ratio")):
        if "aperture" in state and key in preset.get("camera", {}):
            writes["dof." + key] = {"was": state["aperture"][index], "wrote": preset["camera"][key]}
    film = (state.get("stages") or {}).get("film") or {}
    neutral = (film.get("temperature"), film.get("tint")) == (look_spec.NEUTRAL_WHITE, 10.0)
    if "white_balance" in state and "temperature" in film and not neutral:
        was = state["white_balance"]
        for index, (key, wrote) in enumerate((("use_white_balance", True),
                                              ("white_balance_temperature", film["temperature"]),
                                              ("white_balance_tint", film["tint"]))):
            writes["view." + key] = {"was": was[index], "wrote": wrote}
    return writes


def _show_compositor(screens):
    """Run the compositor in the camera view of ``screens``' 3D views. Take Off does not switch them back: a 3D view
    has no identity Blender keeps (Swap Areas frees and copies views, and their addresses are reused), so a restore
    could reach a view of the person's; this is as before this fix (doc/angelo/camera_look.rst, limits)."""
    for screen in screens:
        for area in live_windows.screen_areas(screen):
            for space in (s for s in area.spaces if s.type == "VIEW_3D"):
                space.shading.use_compositor = "CAMERA"


def _established(state):
    """The record's writes that its look could have made: the bokeh fields its preset or its recorded overrides set,
    and white balance only for a film that sets one (an entry for anything else is not the look's)."""
    preset = look_spec.PRESETS.get(state.get("preset"), {})
    fields = {"dof." + key for key in preset.get("camera", {}) if key != "breathing"}
    fields |= {"dof." + key for key in state.get("overrides") or () if isinstance(key, str)}
    film = (state.get("stages") or {}).get("film") or {}
    if film and (film.get("temperature"), film.get("tint")) != WHITE_DEFAULT:
        fields |= {"view.use_white_balance", "view.white_balance_temperature", "view.white_balance_tint"}
    return {key: item for key, item in state["writes"].items() if key in fields}


def _unanimated(writes, data, scene):
    """``writes`` without a setting any animation that can reach it names, in any state (muted, set aside, on a
    strip): keys or a driver there are the person's, and its static value is theirs too."""
    paths = {"dof": [], "view": look_autofocus_anim.animation_paths(scene) if scene is not None else []}
    if data is not None:
        for owner in [data] + [obj for obj in bpy.data.objects if obj.data == data]:
            paths["dof"] += look_autofocus_anim.animation_paths(owner)
    keep = {}
    for key, item in writes.items():
        where, attr = key.split(".", 1)
        if not any(look_autofocus_anim._names(path, attr) for path in paths.get(where, ())):
            keep[key] = item
    return keep


def _restore_writes(state, data, view, scene=None):
    owners = {"dof": data.dof if data is not None else None, "view": view}
    if state.get("owner") and isinstance(state.get("writes"), dict):   # The ledger of a look with its token,
        if look_writes.corroborated(data, state["writes"], state.get("camera_token")):   # Its copy on the camera.
            writes = _unanimated(_established(state), data, scene)
            look_writes.restore(look_writes.valid_writes(writes, owners), owners)
            look_writes.drop_writes(data, state["writes"], state.get("camera_token"))
    else:
        look_writes.restore(_unanimated(legacy_writes(state), data, scene),
                            {"dof": data.dof if data is not None else None, "view": view}, exact=False)


def _with_exposure(preset, stages, resolved, shift):
    """``stages`` with the film stage's exposure moved by ``shift`` stops from what the look itself sets."""
    film = dict((stages or {}).get("film", {}))
    low, high, _default = look_spec.STAGES["film"]["exposure"]
    total = resolved.get("film", {}).get("exposure", 0.0) + shift
    if not low <= total <= high:
        raise _refuse("exposure %+.2f stops puts the film's exposure at %+.2f, beyond %g to %g: lower the look's "
                      "film exposure or choose closer settings" % (shift, total, low, high))
    film["exposure"] = total
    return look_spec.resolve(preset, dict(stages or {}, film=film))


@look_owned.one_scan
def apply(scene, camera, preset="CLEAN", stages=None, camera_values=None, breathing=0.0, show_in_viewport=False,
          screens=(), exposure=None):
    """Apply a look to ``scene`` seen through ``camera``; returns the receipt. ``breathing`` is the coefficient
    (0: none). ``exposure`` (``look_spec.exposure_stops``) moves the film's exposure by the stops between reference
    settings and the camera's. A CLEAN look with nothing else asked takes the look off."""
    resolved = look_spec.resolve(preset, stages or {})
    shift = None
    if exposure:
        shift = look_spec.exposure_stops(exposure, camera.data.dof.aperture_fstop)
        resolved = _with_exposure(preset, stages, resolved, shift)
    values = dict(look_spec.PRESETS[preset].get("camera", {}))
    values.pop("breathing", None)
    for key, value in (camera_values or {}).items():
        if key not in look_spec.CAMERA or key == "breathing":
            raise _refuse("camera takes: aperture_blades, aperture_rotation, aperture_ratio")
        low, high = look_spec.CAMERA[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise _refuse("camera.%s must be a number from %g to %g" % (key, low, high))
        values[key] = value
    low, high = look_spec.CAMERA["breathing"]
    if not low <= breathing <= high:
        raise _refuse("breathing must be from %g to %g" % (low, high))
    state = state_of(scene)
    if not resolved and not values and not breathing:
        return clear(scene, camera)
    if _occupied(scene):
        raise _refuse("this scene has a value at %s that is not a Camera Look record (yours, or one you edited), where "
                      "the look keeps its record: rename or remove it first" % STATE)
    drop_copy = not state and _raw(scene) is not None   # A record this scene cannot be shown to own.
    if drop_copy:
        copied = json.loads(_raw(scene))
        tree = scene.compositing_node_group
        if tree is not None and any(n.get(look_nodes.MARK) == copied.get("owner") for n in tree.nodes):
            raise _refuse("this scene's compositor holds a Camera Look its record cannot be shown to own (a copied "
                          "scene's): take that look off in the scene it came from, or remove its node first")
    look_data, look_object = _look_camera(scene, state, camera)
    switching = bool(state) and (look_data != camera.data if look_data is not None else bool(state.get("camera")))
    current = {} if switching else state   # The look this apply replaces on this camera.
    tokens, cameras, groups = _other_looks(scene)
    if [t for t in look_owned.holders(camera.data) if t in tokens] or camera.data in cameras:
        raise _refuse("%s's camera data holds another scene's Camera Look; take that look off first, or give this "
                      "camera its own data" % camera.name)   # Every refusal comes before any change.
    animated = camera.data.animation_data is not None and camera.data.animation_data.action is not None
    if breathing and (animated or look_owned.foreign_lens(camera, current, None if switching else look_object)):
        raise _refuse("%s's focal length has keys or a driver; focus breathing would replace them: remove them "
                      "first, or apply the look without breathing" % camera.name)
    occupied = [key for key in (BASE_LENS, LENS_DRIVER) if key in camera.data]
    adopted = look_owned.adoptable(camera.data)   # The look's own leftovers, provably untouched: taken back.
    occupied = [key for key in occupied if key not in adopted]
    if breathing and occupied and any(look_owned.reads_key(camera.data, key) for key in occupied):
        raise _refuse("%s has %s, which a driver in this file may read: breathing would rewrite it; remove that "
                      "driver or the marks first, or apply the look without breathing" % (camera.name,
                                                                                         " and ".join(occupied)))
    if breathing and occupied and look_owned.owned_breathing(
            camera.data, None if switching else look_object or camera, current) is None:
        raise _refuse("%s has %s the look cannot show is its own, unchanged: breathing would replace it; remove it "
                      "first, or apply the look without breathing" % (camera.name, " and ".join(occupied)))
    camera_token = state.get("camera_token") if not switching and state.get("owner") else None
    present = look_owned.WRITES in camera.data   # By the key itself: a stored None pointer is a value too.
    copy = camera.data[look_owned.WRITES] if present else None
    stale = present and look_owned.WRITES not in adopted and (
                         switching or not state.get("owner") or type(copy) is not str
                         or copy != look_writes.writes_text(state.get("writes") or {}, state.get("camera_token"))
                         or not look_owned.pristine(camera.data, look_owned.WRITES)
                         or look_owned.reads_key(camera.data, look_owned.WRITES))
    held = [key for key, taken in ((OWNER, look_owned.owner_occupied(camera.data) or (
        camera_token and look_owned.entry_edited(camera.data, camera_token))
        or OWNER in camera.data and look_owned.names_key(OWNER)),   # A group a driver reads: never written into.
        (look_owned.WRITES, stale)) if taken]
    if held:
        raise _refuse("%s has a value at %s that is not this look's (yours, or a copy of another camera's), where the "
                      "look keeps its record: rename or remove it first" % (camera.name, " and ".join(held)))
    node = look_nodes.find(scene, state.get("node"), state.get("owner")) if state else None
    if node is None and state and look_nodes.marked(scene, state.get("node"), state.get("owner")) is not None:
        raise _refuse("the look's compositor node has edits of yours (its group, or its name); undo them, or take "
                      "the look off, which leaves that node to you")
    group = _look_group(scene, state) if node is not None else None
    if node is not None:
        theirs = look_owned_nodes.customized(group, node, state, look_data, look_object)
        if theirs:
            raise _refuse("the look's compositor node has edits of yours (%s); undo them, or take the look off, "
                          "which leaves that node to you" % ", ".join(theirs))
    # Where the new look goes: its own node's group, else the scene's active group (a switch's Take Off leaves the
    # active group and effect where they are).
    target = group if node is not None and not switching else scene.compositing_node_group
    if resolved and target is not None and (node is None or switching) and look_nodes.output_socket(target) is None:
        raise _refuse("the scene's compositor has no Group Output input for the look to feed: add one first")
    occupied = target.nodes.get(look_nodes.NODE_NAME) if target is not None else None
    if resolved and occupied is not None and occupied != node:
        raise _refuse("the scene's compositor has a node named %s that cannot be shown to be this look's (yours, or "
                      "a copied scene's look): rename or remove it first" % look_nodes.NODE_NAME)
    if resolved and target is not None and (target in groups
                                           or [n for n in target.nodes if n.get(look_nodes.MARK) in tokens]):
        raise _refuse("the scene's compositor holds another scene's Camera Look; take that look off first, or give "
                      "this scene its own compositing node group")
    kept, reuse = {}, None
    if switching:   # Another camera's look: put that camera back first; its node is reused (the output not moved).
        legacy, mine = node is not None and not state.get("owner"), node is not None and bool(state.get("owner"))
        kept = {k: state[k] for k in ("node", "inputs", "group", "group_print") if k in state} if mine else {}
        result = {"cleared": False} if legacy else clear(scene, camera, keep_node=node is not None)
        if result.get("cleared") is False:
            raise _refuse("the look on this scene belongs to %s, which Take Off needs to put back first: take the "
                          "look off with that camera" % (state.get("camera") or "another camera"))
        reuse = state.get("owner") if kept else None   # The reused node keeps its token (and so its mark).
        state = dict(kept)
        if not kept:
            node, group = None, None
    if drop_copy and _raw(scene) is not None:   # After every refusal: the copy of another scene's record goes.
        del scene[STATE]
    token = state.get("owner") or (reuse if switching else None) or look_owned.new_token()
    data, view = camera.data, scene.view_settings
    _restore_writes(state, data, view, scene)   # A look is whole: start from the person's settings.
    writes = {}
    camera_token = camera_token or look_owned.new_token()   # This camera's own evidence, never another camera's.
    look_owned.own(data, camera_token)
    for key, value in values.items():
        look_writes.write(writes, "dof." + key, data.dof, key, int(value) if key == "aperture_blades" else float(value))
    lens_record = _breathing(scene, camera, breathing, state, token, None if switching else look_object, camera_token)
    film = resolved.get("film")
    if film and (film["temperature"], film["tint"]) != WHITE_DEFAULT:
        look_writes.write(writes, "view.use_white_balance", view, "use_white_balance", True)
        look_writes.write(writes, "view.white_balance_temperature", view, "white_balance_temperature",
                         film["temperature"])
        look_writes.write(writes, "view.white_balance_tint", view, "white_balance_tint", film["tint"])
    data[look_owned.WRITES] = look_writes.writes_text(writes, camera_token)   # Its corroborating copy on the camera.
    record = {"owner": token, "scene": ident(scene), "camera": camera.name, "camera_data": ident(data),
              "camera_object": ident(camera), "writes": writes, "preset": preset, "stages": resolved,
              "breathing": breathing, "lens_record": lens_record, "camera_token": camera_token,
              "overrides": sorted(camera_values or {})}
    if node is not None and (state.get("owner") or kept):   # Its node stays recorded until replaced or removed.
        record.update(node=state.get("node"), inputs=state.get("inputs"), group=state.get("group"),
                      group_print=state.get("group_print"))
    elif node is not None:   # A 2.2.0 look's node: recorded as the look's from now on.
        record.update(node={"tree": ident(group), "id": node.angelo_identifier})
    scene[STATE] = json.dumps(record)   # What is written so far, before the compositor: Take Off can undo it all.
    legacy_owner = state.get("owner") or bool(kept)   # A record of the node's own (the look's, or kept on a switch).
    look = look_nodes.build(resolved, token) if resolved else None
    if look is not None:
        if node is not None:
            old = node.node_tree
            look_owned_nodes.remove_input_drivers(group, node)
            node, changed = look_nodes.insert(group, look, token, node)
            changed = (state.get("node") or {}).get("changed")
            if legacy_owner:
                look_nodes.drop(old, state.get("group"), state.get("group_print"))
        else:
            group, _made = look_nodes.compositing_group(scene)
            node, changed = look_nodes.insert(group, look, token)
        record["node"] = {"tree": ident(group), "id": node.angelo_identifier, "changed": changed}
        scene[STATE] = json.dumps(record)   # The node is in: recorded before its drivers, so Take Off can find it.
        record["inputs"] = _drive_node(scene, group, node, camera)
        record["group"] = ident(look)
        record["group_print"] = look_owned.tree_print(look)
        record["node"] = {"tree": ident(group), "id": node.angelo_identifier, "changed": changed,
                          "wiring": look_owned_nodes.wiring(node)}
    elif node is not None:
        old = node.node_tree
        look_nodes.remove(group, node, (state.get("node") or {}).get("changed"))
        if legacy_owner:
            look_nodes.drop(old, state.get("group"), state.get("group_print"))
        for key in ("node", "inputs", "group", "group_print"):
            record.pop(key, None)
    if show_in_viewport:
        _show_compositor(screens)
    dof = data.dof
    receipt = {"preset": preset, "stages": list(resolved), "camera": camera.name, "breathing": breathing,
               "group": look.name if look else None, "bokeh": {key: getattr(dof, key) for key in
                                                                ("aperture_blades", "aperture_rotation",
                                                                 "aperture_ratio")}}
    if shift is not None:
        record["exposure_stops"] = receipt["exposure_stops"] = shift
    scene[STATE] = json.dumps(record)
    return receipt


@look_owned.one_scan
def clear(scene, camera=None, keep_node=False):
    """Take the look off with ``camera`` (needed, as before this fix: without one nothing changes): its own compositor
    node, group and breathing driver, and each setting it wrote that still reads what it wrote, on the camera it was
    applied to. With no look on it changes nothing. A look node carrying the person's edits, or in a compositing
    group another scene also uses, is left to them (``kept``)."""
    state = state_of(scene)
    raw = json.loads(_raw(scene)) if _raw(scene) is not None and not state else {}
    copied = (raw.get("scene") or {}).get("run") == look_owned.RUN   # Proven another scene's; an ambiguous one stays.
    receipt = {"preset": "CLEAN", "stages": [], "camera": camera.name if camera else state.get("camera", ""),
               "breathing": 0.0, "group": None, "cleared": bool(state)}
    if copied:   # Another scene's record Blender copied here: drop the copy, nothing of a look is here.
        del scene[STATE]
    if not state:
        return receipt
    token = state.get("owner")
    proven = ((state.get("scene") or {}).get("run") == look_owned.RUN)   # This scene's, within the loaded file.
    if camera is None:   # As before this fix: Take Off is a camera's; without one nothing is changed.
        receipt.update(cleared=False, kept={"camera": "needed", "why": "camera"})
        return receipt
    data, look_object = _look_camera(scene, state, camera)
    ctoken = state.get("camera_token") or token
    holding = [d for d in bpy.data.cameras if ctoken in look_owned.holders(d)] if data is None and token else []
    if holding and not proven:   # Its camera is there, not given (or a copy makes two): nothing changes now.
        receipt.update(cleared=False, kept={"camera": state.get("camera", ""),
                                            "why": "copies" if len(holding) > 1 else "elsewhere"})
        return receipt
    if data is None and not token and not state.get("camera") and camera is not None:
        data, look_object = camera.data, camera   # A 2.2.0 look that kept no camera: the one named, as then.
    node = look_nodes.find(scene, state.get("node"), token) if not keep_node else None
    if node is not None:
        group = _look_group(scene, state)
        theirs = look_owned_nodes.customized(group, node, state, data, look_object)
        if theirs:
            receipt["kept"] = {"node": node.name, "edits": theirs, "why": "edits"}   # Its marks stay too.
        else:
            old = node.node_tree
            record = state.get("node") or {}
            look_nodes.remove(group, node, record.get("changed"))
            if token:
                look_nodes.drop(old, state.get("group"), state.get("group_print"))
    _restore_writes(state, data, scene.view_settings, scene)
    if data is not None:   # Its camera is gone: no other camera gets its settings.
        if camera is not None and data == camera.data:
            look_owned.remove_breathing(data, look_object, state)   # Only on the camera given, as before this fix:
        if token:                                                    # a matching definition alone proves no more.
            look_owned.disown(data, ctoken)
    del scene[STATE]
    return receipt
