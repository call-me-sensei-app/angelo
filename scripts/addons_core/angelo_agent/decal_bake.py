# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake a host's decals down into its textures, for export (doc/angelo/decals.rst, "Baking decals down").

Game engines and glTF carry one texture set per object, not floating decal meshes, so ``bake`` writes base colour,
roughness + metallic and a tangent-space normal map in the host's own UVs with every decal in them:

1. The host alone: each channel as Cycles emits it (``bake_maps_emit``: the same Emit graphs the Bake Maps job uses,
   so any node tree bakes), and its normal map with Cycles' Normal bake.
2. Each decal layer, lowest first, from the decals onto the host (selected to active, rays from just above the
   host's surface): the same channels, which are already weighted by the decal's coverage (its alpha), plus that
   weight (``WEIGHT``). A texel no decal covers is left clear (its alpha stays 0).
3. In NumPy, each layer over the result: colour = decal + result x (1 - weight); normals mixed by weight and
   normalised. Images are packed into the file, so a saved .blend or a glTF export carries them.

The host's material slots then show one baked material (Principled BSDF, an ORM image's G and B as roughness and
metallic as glTF reads them) and its decals are hidden, marked baked. ``unbake`` puts the materials back and shows
the decals again; Undo does the same. The host needs a UV map (a refusal names it). Main thread only; blocking: the
bakes run in Cycles (CPU or the person's device), about 0.3 s each at 1024 px on Mac 1 plus the texels' own setup.
"""

import contextlib
import uuid
import zlib

import bpy
import numpy as np

from . import bake_maps_emit, bake_maps_plan, color_spaces, decal, decal_bake_records as records, live_target
from .bake_maps_encode import srgb_encode
from .decal_spec import Refused
from .job_bake_targets import TargetNodes
from .job_spec import JobRequestError

RESOLUTIONS = (512, 1024, 2048, 4096)
UNBAKED, OUTPUTS = records.UNBAKED, records.OUTPUTS   # The host's records, by identity (decal_bake_records).
unbake = records.unbake
GONE = "The bake's scene or view layer is gone"
PREFIX = records.PREFIX
SETTINGS = ((("render", "engine"), 'CYCLES'), (("cycles", "samples"), 4))   # What a bake sets on its scene.


def _image(name, size, colour=(0.0, 0.0, 0.0, 0.0)):
    image = bpy.data.images.new(name, size, size, alpha=True, float_buffer=True)
    image.generated_color = colour
    color_spaces.mark_stored(image.colorspace_settings)   # Data: the stored values, never converted.
    return image


def _pixels(image):
    data = np.empty(image.size[0] * image.size[1] * 4, dtype=np.float32)
    image.pixels.foreach_get(data)
    return data.reshape(image.size[1], image.size[0], 4)


def _materials(host):
    """The host's materials a bake writes into, or Refused when it has none."""
    materials = [slot.material for slot in host.material_slots if slot.material is not None]
    if not materials:
        raise Refused("%s has no material to bake into; give it one first" % host.name)
    return materials


def _owner(scene, path):
    return getattr(scene, path[0])


def _uv_name(host):
    """The UV map the baked material samples (the render one), which every pass bakes onto too."""
    return next((layer.name for layer in host.data.uv_layers if layer.active_render), host.data.uv_layers[0].name)


def _revision(obj):
    """What a decal contributes: its placement, its settings and its materials as they are now."""
    from . import decal_images, decal_material_controls as controls_mod
    settings = obj.angelo_decal
    item = decal_images.item_of(obj)
    kind = item.kind if item is not None else ""
    rough = round(float(getattr(settings, "roughness", controls_mod.DEFAULT_ROUGHNESS)), 6) \
        if (kind == "IMAGE" and settings.finish == "OWN") else None
    nstr = round(float(getattr(settings, "normal_strength", controls_mod.DEFAULT_NORMAL_STRENGTH)), 6) \
        if kind == "NORMAL" else None
    return (tuple(round(v, 6) for row in obj.matrix_world for v in row), obj.hide_render, round(settings.opacity, 6),
            settings.item, settings.finish, settings.material, settings.layer, round(settings.offset, 9),
            str(getattr(settings, "projection", "PLANAR")),
            round(float(getattr(settings, "angle", 80.0)), 4),
            round(float(getattr(settings, "crease", 75.0)), 4),
            round(float(getattr(settings, "fade", 0.0)), 4),
            rough, nstr,
            tuple(records._shape(slot.material) if slot.material else None for slot in obj.material_slots))


def _modifiers(host):
    """The host's modifiers as they shape the bake: each one's type, visibility and settings (a render subdivision
    level changed between passes shows)."""
    from .decal_fingerprint import _struct
    return tuple((mod.name, mod.type, mod.show_render, mod.show_viewport, _struct(mod)) for mod in host.modifiers)


def _eligible(host, layer):
    """The decals a bake of ``host`` takes in ``layer``: its own, not yet baked, with faces, in that layer."""
    return [obj for obj in decal.decals_of(host)
            if not obj.angelo_decal.baked and len(obj.data.polygons) and _in(layer, obj)]


def _shape_keys(host):
    keys = getattr(host.data, "shape_keys", None)
    return tuple((block.name, round(block.value, 6), block.mute) for block in keys.key_blocks) if keys else ()


def _placed(decals):
    return {obj.session_uid: _revision(obj) for obj in decals}


def _uvs(host):
    """The host's UV map the bake uses, as it is now."""
    layer = host.data.uv_layers.get(_uv_name(host))
    if layer is None:
        return None
    data = np.empty(len(layer.data) * 2, dtype=np.float32)
    layer.data.foreach_get("uv", data)
    return "%s:%08x" % (layer.name, zlib.crc32(data.tobytes()))


def _alive(obj):
    try:
        obj.session_uid
        return True
    except ReferenceError:
        return False


def _in(layer, obj):
    return live_target.holds(layer.objects, obj)


@contextlib.contextmanager
def _settings(scene):
    """Cycles at the bake's samples for one synchronous bake, then each setting put back while it still holds the
    bake's value (exception-safe, one by one): nothing temporary is left in the file between steps, so a save, a
    Cancel or the person's own edit between them never meets the bake's values."""
    changed = []
    try:
        for path, value in SETTINGS:
            before = getattr(_owner(scene, path), path[1])
            if before != value:
                setattr(_owner(scene, path), path[1], value)
                changed.append((path, before, value))
        yield
    finally:
        for path, before, value in reversed(changed):
            try:
                if getattr(_owner(scene, path), path[1]) == value:
                    setattr(_owner(scene, path), path[1], before)
            except (AttributeError, ReferenceError, TypeError):
                pass


class _Bake:
    """Cycles bakes of one host into a scratch image, each in the scene, view layer and window the bake was asked for
    (a card's own, ``card_scene.scene_of``; else the context's), held by identity (``live_target``): a stepped bake
    spans timer ticks, whose context is whichever window Blender runs them in, and a load between two frees them.
    Every bake runs under that window (outer override) and that scene and view layer (inner); the scene's engine and
    samples are the bake's only during each synchronous bake (``_settings``). Each bake is checked by the native
    bake against what it staged (``angelo_materials``, ``angelo_image``): a material changed between steps, or an image
    of the person's in its place, is refused before anything is cleared."""
    scene = live_target.SceneAttribute()
    layer = live_target.ViewLayerAttribute()
    window = live_target.WindowAttribute()

    def __init__(self, context, host, decals, scene=None, view_layer=None, window=None):
        """Every check, and no write: a refused bake leaves everything as it was."""
        self.materials = _materials(host)
        records.refuse_shared(host)
        records.refuse_linked(host)
        records.check_scene(host, scene if scene is not None else context.scene)   # A re-bake: from its scene.
        only_render = [mod.name for mod in host.modifiers if mod.show_render and not mod.show_viewport]
        if only_render:   # What renders is not what Angelo can check before or between passes.
            raise Refused("%s has a modifier that only renders (%s): show it in the viewport too, or turn it off, "
                          "then bake" % (host.name, only_render[0]))
        now = records.layout(host)   # Once (about 0.5 s on a million faces): the record and the checks share it.
        records.check_rebake(host, now)   # A baked host's record restorable and its slots as the bake left them.
        self.originals = records.originals(host, now)   # Read now: a legacy record upgraded before any write.
        scene = scene if scene is not None else context.scene
        if view_layer is None:
            current = getattr(context, "view_layer", None)
            candidates = ([current] if context.scene == scene and current is not None else []) + \
                [layer for layer in scene.view_layers if layer != current]
            candidates = [layer for layer in candidates if _in(layer, host)]
            view_layer = max(candidates, key=lambda layer: sum(_in(layer, obj) for obj in decals), default=None)
        if view_layer is None or not _in(view_layer, host):
            raise Refused("%s is not in a view layer of the scene %s" % (host.name, scene.name))
        self.decals = [obj for obj in decals if _in(view_layer, obj)]   # What this layer shows; never another scene's.
        if not self.decals:
            raise Refused("%s has no decals to bake in the view layer %s" % (host.name, view_layer.name))
        self.context, self.host, self.scene, self.layer = context, host, scene, view_layer
        self.mesh, self.layout, self.placed = host.data, now, _placed(self.decals)
        self.slots, self.uvs = [slot.material for slot in host.material_slots], _uvs(host)
        self.shaders = [records._shape(material) for material in self.materials]
        self.mods, self.frame = _modifiers(host), (scene.frame_current, scene.frame_subframe)
        self.keys = _shape_keys(host)
        self.rendered_materials = {}
        self.windowed = window is not None
        if window is not None:
            self.window = window
        self.verify()   # The UV map it bakes onto is on the evaluated mesh too.

    def verify(self, full=False):
        """One revision across the whole bake: the host (its mesh, slots with empties, materials as they shade, UV
        map, also as evaluated) and its decals (each still in the bake's layer, placed, set and shaded as at the
        start). Checked before every pass and at publication: anything changed between passes refuses, and the
        earlier bake stays as it was. ``full``: also which faces use which slot (``records.layout``, about 0.5 s on
        a million faces, so at the start and at publication only)."""
        host, (scene, layer) = self.host, self.held()
        if host.data != self.mesh or [slot.material for slot in host.material_slots] != self.slots \
                or (full and records.layout(host) != self.layout) or _uvs(host) != self.uvs \
                or [records._shape(material) for material in _materials(host)] != self.shaders \
                or _modifiers(host) != self.mods or (scene.frame_current, scene.frame_subframe) != self.frame \
                or _shape_keys(host) != self.keys:
            raise Refused("%s's mesh, slots, materials or UV map changed during the bake; bake again" % host.name)
        if not all(_alive(obj) and _in(layer, obj) for obj in self.decals) or _placed(self.decals) != self.placed \
                or {obj.session_uid for obj in _eligible(host, layer)} != set(self.placed):   # One added too.
            raise Refused("A decal of %s was moved, edited, hidden from its layer or deleted during the bake; bake "
                          "again" % host.name)
        with self.where():   # Its own layer, evaluated there (a layer never shown has no graph yet).
            evaluated = host.evaluated_get(bpy.context.evaluated_depsgraph_get())
        if getattr(evaluated.data, "uv_layers", None) is None or evaluated.data.uv_layers.get(_uv_name(host)) is None:
            raise Refused("%s's UV map %s is not on its evaluated mesh (a modifier removes it): bake without that "
                          "modifier, or give the result a UV map" % (host.name, _uv_name(host)))

    def held(self):
        """The bake's scene and view layer, live; Refused once either is gone."""
        scene, layer = self.scene, self.layer
        if scene is None or layer is None:
            raise Refused(GONE)
        return scene, layer

    @contextlib.contextmanager
    def where(self, **members):
        """Its window (outer), then its scene and view layer with ``members`` (inner): never the timer's context."""
        scene, layer = self.held()
        with contextlib.ExitStack() as stack:
            window = self.window
            if self.windowed and window is None:   # Its window closed: never another window's in its place.
                raise Refused("The bake's window closed; bake again")
            if window is not None:
                stack.enter_context(self.context.temp_override(window=window))
            stack.enter_context(self.context.temp_override(scene=scene, view_layer=layer, **members))
            yield scene, layer

    def run(self, size, bake_type, emits=None, sources=(), reach=0.0):
        """One Cycles bake into a fresh scratch image (so a written image is one the bake marked changed); its
        pixels, or Refused."""
        self.verify()
        nodes, graphs, image = None, [], None
        # Blender's bake writes these on the original data: each put back after the pass (the active UV map pinned to
        # the one the material samples, so a normal map's tangents follow it; a Multires' UV smoothing).
        uv_layers = self.host.data.uv_layers
        active_uv = uv_layers.active
        smoothing = {mod.persistent_uid: mod.uv_smooth for mod in self.host.modifiers if mod.type == 'MULTIRES'}
        allowed = ({slot.material for obj in sources for slot in obj.material_slots if slot.material}
                   if sources else set(self.materials))
        try:
            evaluated = bake_maps_plan.materials_of(sources or [self.host], self.layer, self.rendered_materials)
            shaded = [material for material in evaluated if material in allowed]
            uv_layers.active = uv_layers[_uv_name(self.host)]
            image = _image("Angelo Decal Bake Scratch", size)
            nodes = TargetNodes(self.host, image, self.materials)
            nodes.apply()
            if bake_type == 'EMIT':
                for material in shaded:
                    record = bake_maps_emit.new_record(material)
                    graphs.append(record)
                    bake_maps_emit.emit(material, emits, record)
                nodes.activate()
            objects = [*sources, self.host]
            properties = {"type": bake_type, "use_clear": True, "target": 'IMAGE_TEXTURES', "save_mode": 'INTERNAL',
                          "margin": 0 if sources else 8, "margin_type": 'EXTEND',
                          "use_selected_to_active": bool(sources),
                          # What it staged, by session UID: the native bake refuses any other material or image.
                          "angelo_materials": " ".join(str(m.session_uid) for m in shaded) or "0",
                          "angelo_image": str(image.session_uid),
                          "uv_layer": _uv_name(self.host)}   # The map the baked material samples.
            if bake_type == 'NORMAL':
                properties.update(normal_space='TANGENT', normal_r='POS_X', normal_g='POS_Y', normal_b='POS_Z')
            if sources:
                properties.update(use_cage=False, cage_extrusion=reach, max_ray_distance=reach * 2.0)
            with self.where(active_object=self.host, object=self.host, selected_objects=objects,
                            selected_editable_objects=objects) as (scene, _layer), _settings(scene):
                result = bpy.ops.object.bake(**properties)
            if result != {'FINISHED'} or not image.is_dirty:
                raise Refused("The bake of %s did not finish; bake again" % self.host.name)
            return _pixels(image)
        except JobRequestError as error:
            raise Refused(str(error)) from None
        finally:   # Each resource on its own: one a handler deleted never keeps the others.
            if nodes is not None:
                nodes.restore()
            for record in graphs:
                try:
                    bake_maps_emit.restore(record)
                except ReferenceError:
                    pass
            if image is not None:
                try:   # By identity: a namesake is never touched.
                    bpy.data.images.remove(image)
                except ReferenceError:   # Already gone (an Outliner delete).
                    pass
            try:
                # Look for the original layer among the live layers before using its RNA pointer.
                previous_uv = next((layer for layer in uv_layers if layer == active_uv), None)
                if previous_uv is not None:
                    uv_layers.active = previous_uv
                for mod in self.host.modifiers:
                    if (mod.type == 'MULTIRES' and mod.persistent_uid in smoothing
                            and mod.uv_smooth != smoothing[mod.persistent_uid]):
                        mod.uv_smooth = smoothing[mod.persistent_uid]
            except ReferenceError:
                pass


def bake_steps(context, host, size=1024, scene=None, view_layer=None, window=None):
    """The bake as steps: yields ``(done, total)`` after each Cycles bake and returns the facts (StopIteration's
    value). ``scene``, ``view_layer``, ``window``: where to bake (a card's own; default the context's), held through
    every step. Closing the generator part way (Cancel) leaves the host as it was; nothing is written to it until the
    last step, and the scene holds the bake's settings only during each bake."""
    if host.type != 'MESH' or not host.data.uv_layers:
        raise Refused("%s has no UV map: lay out its UVs first (UV Layout), then bake" % host.name)
    if size not in RESOLUTIONS:
        raise Refused("size must be one of %s" % ", ".join(map(str, RESOLUTIONS)))
    from . import decal_props
    decal_props.flush(host=host)   # Apply any pending scripted projection/fade edits before baking.
    decals = [obj for obj in decal.decals_of(host) if not obj.angelo_decal.baked and len(obj.data.polygons)]
    if not decals:
        raise Refused("%s has no decals to bake" % host.name)
    session = _Bake(context, host, decals, scene, view_layer, window)
    decals = session.decals
    layers = sorted({obj.angelo_decal.layer for obj in decals})
    reach = max(obj.angelo_decal.offset for obj in decals) * 3.0
    total, done = 3 + 3 * len(layers), 0
    yield done, total
    colour = session.run(size, 'EMIT', "BASE_COLOR")
    done += 1
    yield done, total
    scalars = session.run(size, 'EMIT', (bake_maps_emit.PACK, ("ROUGHNESS", "METALLIC", "WEIGHT")))
    done += 1
    yield done, total
    normal = session.run(size, 'NORMAL')
    done += 1
    yield done, total
    weight = np.where(scalars[..., 2:3] > 1e-6, scalars[..., 2:3], 1.0)
    colour, rough_metal = colour[..., :3] / weight, scalars[..., :2] / weight
    normal = normal[..., :3] * 2.0 - 1.0
    covered = np.zeros(colour.shape[:2], dtype=bool)
    for layer in layers:
        sources = [obj for obj in decals if obj.angelo_decal.layer == layer]
        d_colour = session.run(size, 'EMIT', "BASE_COLOR", sources, reach)
        done += 1
        yield done, total
        d_scalars = session.run(size, 'EMIT', (bake_maps_emit.PACK, ("ROUGHNESS", "METALLIC", "WEIGHT")),
                                sources, reach)
        done += 1
        yield done, total
        d_normal = session.run(size, 'NORMAL', None, sources, reach)
        done += 1
        hit = (d_scalars[..., 3:4] > 0.5)                      # Baked texels have alpha 1; clear ones 0.
        alpha = np.clip(d_scalars[..., 2:3], 0.0, 1.0) * hit
        covered |= alpha[..., 0] > 1e-3
        colour = d_colour[..., :3] * hit + colour * (1.0 - alpha)
        rough_metal = d_scalars[..., :2] * hit + rough_metal * (1.0 - alpha)
        mixed = (d_normal[..., :3] * 2.0 - 1.0) * alpha + normal * (1.0 - alpha)
        normal = mixed / np.maximum(np.linalg.norm(mixed, axis=-1, keepdims=True), 1e-6)
        if done < total:
            yield done, total
    return _finish(host, decals, size, colour, rough_metal, normal, int(covered.sum()), session)


def bake(context, host, size=1024, scene=None, view_layer=None, window=None):
    """Bake ``host``'s visible decals into new packed images and a baked material at once; returns the facts."""
    steps = bake_steps(context, host, size, scene, view_layer, window)
    while True:
        try:
            next(steps)
        except StopIteration as finished:
            return finished.value


def _store(previous, name, size, rgb, colour):
    """Write a baked image: the one this host's earlier bake made (``previous``), else a new one. Never looked up by
    name: an image of the person's that has the name keeps it, and the new one gets Blender's next free name."""
    image = previous if isinstance(previous, bpy.types.Image) else bpy.data.images.new(name, size, size, alpha=False)
    if tuple(image.size) != (size, size):
        image.scale(size, size)
    rgba = np.concatenate((np.clip(rgb, 0.0, 1.0), np.ones(rgb.shape[:2] + (1,))), axis=-1)
    if colour:   # Before the pixels: it frees the buffer.
        color_spaces.mark_srgb(image.colorspace_settings)
    else:
        color_spaces.mark_stored(image.colorspace_settings)
    image.pixels.foreach_set(rgba.astype(np.float32).ravel())
    image.update()
    image.pack()
    return image


def _finish(host, decals, size, colour, rough_metal, normal, covered, session):
    scene, view_layer = session.held()
    # Again at publication: its mesh, materials and slots as the bake read them (an Alt+D, an edit between steps).
    records.refuse_shared(host)
    session.verify(full=True)
    # A baked host's record still restorable (an original deleted between steps), with the layout just verified.
    records.check_rebake(host, session.layout)
    # Always new outputs: an earlier bake's are never rewritten. Its own, verified and unused once this bake is
    # published, are retired after it (records.retire), and the new ones take their names.
    earlier, token, reuse = records.retirable(host), uuid.uuid4().hex, {}
    base = _store(reuse.get("base"), PREFIX + host.name + " Base Color", size, srgb_encode(colour), True)
    orm = np.concatenate((np.ones(rough_metal.shape[:2] + (1,)), rough_metal), axis=-1)
    orm_image = _store(reuse.get("orm"), PREFIX + host.name + " ORM", size, orm, False)
    normal_image = _store(reuse.get("normal"), PREFIX + host.name + " Normal", size, normal * 0.5 + 0.5, False)
    material = reuse.get("material")
    if not isinstance(material, bpy.types.Material):
        material = bpy.data.materials.new(PREFIX + host.name)   # Blender's next free name if it is taken.
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    tree.links.new(bsdf.outputs[0], output.inputs["Surface"])
    uv_name = _uv_name(host)
    nodes = []
    for image in (base, orm_image, normal_image):
        uv = tree.nodes.new("ShaderNodeUVMap")
        uv.uv_map = uv_name
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = image
        tree.links.new(uv.outputs[0], texture.inputs[0])
        nodes.append(texture)
    tree.links.new(nodes[0].outputs["Color"], bsdf.inputs["Base Color"])
    split = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(nodes[1].outputs["Color"], split.inputs[0])
    tree.links.new(split.outputs[1], bsdf.inputs["Roughness"])
    tree.links.new(split.outputs[2], bsdf.inputs["Metallic"])
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    normal_map.uv_map = uv_name
    tree.links.new(nodes[2].outputs["Color"], normal_map.inputs["Color"])
    tree.links.new(normal_map.outputs[0], bsdf.inputs["Normal"])
    for index, node in enumerate(tree.nodes):
        node.location = (-300 * (index % 4), -300 * (index // 4))
    from . import material_display_sync
    # Solid view shows the baked look (its images were just written, so they are in memory and cheap to read).
    material_display_sync.sync(material, material_display_sync.CREATED, images=material_display_sync.LOADED)
    outputs = {"base": base, "orm": orm_image, "normal": normal_image, "material": material}
    try:
        with session.where():   # Its window, then its scene and view layer: never the timer's context.
            _publish(host, decals, material, token, outputs, session.originals, scene, view_layer)
    except Exception:   # Nothing published: this bake's new outputs go, the earlier ones are as they were.
        records.discard(outputs)
        raise
    records.retire(host, earlier, outputs)
    return {"host": host.name, "decals": len(decals), "size": size, "covered_texels": covered,
            "images": [base.name, orm_image.name, normal_image.name], "material": material.name}


def _publish(host, decals, material, token, outputs, originals, scene, view_layer):
    """The host's records, slots and decals at once: any failure puts all three back as they were."""
    slots = [slot.material for slot in host.material_slots]
    held = {key: host[key].to_dict() if hasattr(host.get(key), "to_dict") else host.get(key)
            for key in (records.UNBAKED, records.OUTPUTS, records.HIDDEN)}
    try:
        records.record_outputs(host, token, outputs, scene)
        records.record_originals(host, originals)
        for slot in host.material_slots:
            slot.material = material
        records.hide(host, decals, scene, view_layer)
    except Exception:
        for slot, before in zip(host.material_slots, slots):
            slot.material = before
        for key, value in held.items():
            if value is None:
                host.pop(key, None)
            else:
                host[key] = value
        for obj in decals:
            try:
                if records.HIDDEN_IN in obj:
                    records._show(obj, None)
                    obj.angelo_decal.baked = False
            except ReferenceError:
                continue
        raise
