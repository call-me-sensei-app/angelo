# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a texture bake writes into: the target's bake images, and the objects a high-to-low bake reads.

Blender bakes into each material's active, selected Image Texture node (``active_images``), or ``TargetNodes``
points every material at a requested image and restores active/selection/shown nodes (recorded on the scene via
``job_settings`` for save/reopen recovery). UDIM tiles use ``covered_tiles``, ``restorable_tiles``, and
``reload_tiles``. ``check_target`` and ``check_sources`` reject invalid bake targets/sources before start; native
destination records track written revisions. Model-facing refusals are English. Main thread only.
"""

import os
from array import array
from typing import NamedTuple

import bpy

from . import bake_maps_held
from .blend_file_paths import located, tile_file_path
from .job_spec import DATA_MAPS, JobRequestError, check_resolution

IMAGE_SUFFIXES = {"PNG": ".png", "JPEG": ".jpg", "OPEN_EXR": ".exr", "TARGA": ".tga", "TIFF": ".tif", "BMP": ".bmp",
                  "WEBP": ".webp"}
# The float copy costs 16 bytes a pixel: 256 MiB at this bound.
MAX_RESTORE_PIXELS = 4096 * 4096
# What Blender's bake accepts as a source (it converts these to meshes).
SOURCE_TYPES = frozenset({'MESH', 'FONT', 'CURVE', 'SURFACE', 'META'})
TEMPORARY_NODE = "Angelo Bake Target"
RESTORE_KEY, CREATED_KEY = "bake_nodes", "bake_image"
# A new bake image: Non-Color for the maps that hold data (job_spec.DATA_MAPS); float where 8 bits can't hold
# the values.
FLOAT_MAPS = frozenset({"POSITION"})


def active_images(target):
    """The images the target's own materials bake into: each one's active, selected Image Texture node."""
    images = []
    for slot in target.material_slots:
        node = slot.material.node_tree.nodes.active if slot.material and slot.material.node_tree else None
        if node is None or node.bl_idname != "ShaderNodeTexImage" or node.image is None or not node.select:
            raise JobRequestError("Every material of %s needs an active, selected Image Texture node with an image to "
                                  "bake into; or pass image (the resource ID of a loaded image) or resolution (a new "
                                  "image) and the job points the materials at it" % target.name, code="VALIDATION")
        check_image(node.image)
        images.append(node.image)
    if not images:
        raise JobRequestError("%s has no material to bake into; give it a material first" % target.name,
                              code="VALIDATION")
    return list(dict.fromkeys(images))


def check_image(image):
    """Refuse an image a bake cannot write into as a still picture of this file."""
    if image.library is not None:
        raise JobRequestError("The image %s is linked from another file; bake into an image of this file" % image.name,
                              code="UNSUPPORTED")
    if image.type not in {'IMAGE', 'UV_TEST'} or image.source not in {'FILE', 'GENERATED', 'TILED'}:
        raise JobRequestError("%s is not a still image a bake can write into" % image.name, code="UNSUPPORTED")


def new_image_name(target, bake_type):
    """The name a new bake image will really get: ``<target> <Map>``, numbered if that is taken."""
    base = "%s %s" % (target.name, bake_type.title())
    name, number = base[:60], 1
    while bpy.data.images.get(name) is not None:
        number += 1
        name = "%s %d" % (base[:56], number)
    return name


def create_image(name, size, bake_type):
    """A new image for one bake, kept by a fake user until a material uses it."""
    image = bpy.data.images.new(name, size[0], size[1], alpha=False, float_buffer=bake_type in FLOAT_MAPS,
                                is_data=bake_type in DATA_MAPS)
    image.use_fake_user = True
    if bake_type in FLOAT_MAPS:
        image.file_format = 'OPEN_EXR'
    return image


def remove_created(record, scene=None, *, recover=False):
    """Remove the image a job created and did not finish (also from a file saved while the bake ran)."""
    image = bake_maps_held.resolve("images", record, scene, recover=recover)
    if image is not None:
        bpy.data.images.remove(image)
    elif recover:
        return record
    return None if bake_maps_held.release(None, record, scene) else record


def _in_view_layer(view_layer, obj):
    return view_layer.objects.get(obj.name) == obj


def check_target(window, target):
    """What Blender requires of the object baked onto, checked before its job starts."""
    try:
        # Each refusal names the object and what it lacks, so the person or agent fixes that one.
        if target.type != 'MESH':
            raise JobRequestError("%s is not a mesh; bake onto a mesh with faces and a UV map" % target.name,
                                  code="VALIDATION")
        if not target.data.polygons:
            raise JobRequestError("%s has no faces to bake onto" % target.name, code="VALIDATION")
        if not target.data.uv_layers:
            raise JobRequestError("%s has no UV map; unwrap it (UV Layout) before baking" % target.name,
                                  code="VALIDATION")
    except ReferenceError:
        raise JobRequestError("The object to bake onto was removed", code="STALE_REVISION") from None
    active = window.view_layer.objects.active
    if target.mode != 'OBJECT' or (active is not None and active.mode != 'OBJECT'):
        raise JobRequestError("Switch to Object Mode before baking", code="VALIDATION")
    if not _in_view_layer(window.view_layer, target) or target.hide_render:
        raise JobRequestError("%s is excluded from the view layer or disabled in renders; a bake needs it enabled"
                              % target.name, code="VALIDATION")


TRANSFORM = ("%s has a zero or invalid scale on some axis, so the bake can't use its transform; correct its scale "
             "and bake again")


def check_transform(obj, inverse=True):
    """Refuses ``obj`` when the bake can't use its world matrix: Object.angelo_bake_transform_usable, the very rule
    Blender's bake applies (BKE_object_angelo_bake_matrix_usable; ``inverse`` when the bake inverts it: a target
    projected onto by extrusion or with normals in object space, every source; a custom cage is only moved forward).
    A failed inverse gives the bake's rays no direction, and a tangent normal map's misses then read as baked."""
    if not obj.angelo_bake_transform_usable(inverse=inverse):
        raise JobRequestError(TRANSFORM % obj.name, code="VALIDATION")


def check_transforms(target, sources, cage, project, object_normals):
    """The world matrices a bake that runs will use, however its distances were chosen (the rule the bake operator
    applies again, angelo_bake_transforms_check): the target moved forward always, inverted when the bake projects
    onto it by extrusion (``project`` with no ``cage``) or turns normals into object space (``object_normals``); each
    source inverted when it ``project``s; a custom ``cage`` only moved forward. Call it only for a bake that runs: a
    set folded to constants runs no bake and needs none."""
    try:
        check_transform(target, inverse=(project and cage is None) or object_normals)
        if project:
            for source in sources:
                check_transform(source)
            if cage is not None:
                check_transform(cage, inverse=False)
    except ReferenceError:
        raise JobRequestError("An object of this bake was removed", code="STALE_REVISION") from None


def check_planned_transforms(plans, atlas):
    """``check_transforms`` for each texture-set plan's bakes: a plan folded to constants runs none (an atlas still
    bakes each target's coverage by itself); it projects when a step bakes from its sources; OBJECT_NORMAL turns
    normals into the target's own space."""
    for plan in plans:
        if plan.steps or atlas:
            check_transforms(plan.target, plan.sources, plan.cage,
                             project=bool(plan.sources) and any(step.from_sources for step in plan.steps),
                             object_normals=any(step.key == "OBJECT_NORMAL" for step in plan.steps))


def check_sources(window, target, sources, cage):
    """A high-to-low bake's source objects and cage, as Blender's bake needs them."""
    try:
        for source in sources:
            if source.type not in SOURCE_TYPES:
                raise JobRequestError("%s is not a mesh, curve, text, surface or metaball, so it can't be baked from"
                                      % source.name, code="UNSUPPORTED")
            if not _in_view_layer(window.view_layer, source):  # Hidden is fine: Blender shows a source to its bake.
                raise JobRequestError("%s is excluded from the view layer; include its collection to bake from it"
                                      % source.name, code="VALIDATION")
        if cage is None:
            return
        if cage.type != 'MESH' or not _in_view_layer(window.view_layer, cage):
            raise JobRequestError("The cage %s must be a mesh in the view layer" % cage.name, code="VALIDATION")
        if sum(obj.name == cage.name for obj in bpy.data.objects) != 1:
            raise JobRequestError("Angelo finds a cage by its name, and %s names more than one object; rename it"
                                  % cage.name, code="VALIDATION")
        # Modifiers can change either mesh's faces; then only Blender's own check, in its job, can tell.
        if not cage.modifiers and not target.modifiers and _faces(cage) != _faces(target):
            raise JobRequestError("The cage %s must have the same faces as %s (a copy of it, moved or scaled to "
                                  "enclose the sources)" % (cage.name, target.name), code="VALIDATION")
    except ReferenceError:
        raise JobRequestError("An object of this bake was removed", code="STALE_REVISION") from None


def _faces(obj):
    return len(obj.data.polygons), len(obj.data.loops)


class TargetNodes:
    """One image as the bake target of every material of ``target``, for one job."""

    def __init__(self, target, image, materials=None):
        self.target, self.image, self.records = target, image, []
        # The materials to point at the image when the caller knows more than the slots (a texture set: every one the
        # target's render evaluation bakes through, bake_maps_plan.destination_materials).
        self.given = materials

    def materials(self):
        """The target's materials, each once (raises JobRequestError when the job could not point them at the image)."""
        found = list(dict.fromkeys(self.given if self.given is not None else
                                   (slot.material for slot in self.target.material_slots
                                    if slot.material is not None)))
        if not found:
            raise JobRequestError("Give %s a material first; a bake writes through its materials" % self.target.name,
                                  code="VALIDATION")
        for material in found:
            if material.library is not None or material.node_tree is None or not material.is_editable:
                raise JobRequestError("The material %s is linked or has no nodes, so a job can't point it at the image; "
                                      "leave image out to bake into its own active image" % material.name,
                                      code="UNSUPPORTED")
        return found

    def apply(self, scene=None):
        """Point every material at the image; returns what was changed, as plain data for ``restore``."""
        for material in self.materials():
            nodes = material.node_tree.nodes
            record = {"material": bake_maps_held.hold(material, scene),
                      "active": nodes.active.angelo_identifier if nodes.active else None,
                      "textured": [node.angelo_identifier for node in nodes if node.show_texture]}
            self.records.append(record)
            node = next((node for node in nodes if node.bl_idname == "ShaderNodeTexImage" and node.image == self.image),
                        None)
            record["created"] = node is None
            if node is None:
                node = nodes.new("ShaderNodeTexImage")
                record["node"] = node.angelo_identifier
                node.name = node.label = TEMPORARY_NODE
                node.image = self.image
            record.update(node=node.angelo_identifier, select=bool(node.select))
            nodes.active, node.select = node, True
        return self.records

    def activate(self):
        """Adding the Emit graph can move the active node. Restore the bake target before invoking Blender."""
        for record in self.records:
            material = bake_maps_held.resolve("materials", record["material"])
            nodes = material.node_tree.nodes
            node = next(item for item in nodes if item.angelo_identifier == record["node"])
            nodes.active, node.select = node, True

    def restore(self, scene=None):
        self.records = restore(self.records, scene)
        return self.records


def restore(records, scene=None, *, recover=False):
    """Put back the node trees ``TargetNodes.apply`` changed (also from a file saved while the bake ran)."""
    if not isinstance(records, (list, tuple)):
        return records
    pending = []
    for record in reversed(records):
        try:
            material_record = record.get("material")
            material = bake_maps_held.resolve("materials", material_record, scene, recover=recover)
            nodes = material.node_tree.nodes if material is not None and material.node_tree is not None else None
            if nodes is None:
                if recover or not bake_maps_held.release(material, material_record, scene):
                    pending.append(record)
                continue  # The person removed the material meanwhile.
            by_id = {node.angelo_identifier: node for node in nodes}
            node_id, active = record.get("node"), record["active"]
            node = by_id.get(node_id)
            if node is not None and record["created"]:
                nodes.remove(node)
                del by_id[node_id]
            elif node is not None:
                node.select = record["select"]
            if active is None or active in by_id:
                nodes.active = by_id.get(active)
            textured = set(record["textured"])
            for identifier in (textured | {node_id, active}) & by_id.keys():
                shown = identifier in textured
                if by_id[identifier].show_texture != shown:
                    by_id[identifier].show_texture = shown
            if not bake_maps_held.release(material, material_record, scene):
                pending.append(record)
        except (AttributeError, KeyError, TypeError, ReferenceError, RuntimeError):
            pending.append(record)   # The rest are still put back.
    return pending[::-1]


def _pixels(image):
    values = array('f', [0.0]) * len(image.pixels)
    image.pixels.foreach_get(values)
    return values


def snapshot(images):
    """A float copy of each image's pixels, to put back if the bake stops."""
    return [(image, _pixels(image)) for image in images]


class DestinationWrite(NamedTuple):
    revisions: tuple
    written: bool
    refused: bool


def take_destination_evidence(scene):
    """Take the native watch's handoff. Its revisions have the same width as Image RNA."""
    words = scene.pop("_angelo_bake_destinations", ())
    records = {}
    for offset in range(0, len(words), 4):
        uid, pixels, source, flags = words[offset:offset + 4]
        records[uid & 0xFFFFFFFF] = DestinationWrite((pixels, source), bool(flags & 1), bool(flags & 2))
    return records


def staged_nodes(notes, nodes):
    """The native node clipboard compares copied subdata with the staging records."""
    pairs = []
    for record in nodes:
        uid = record["material"]["uid"]
        pairs.extend((uid, element) for element in (record.get("node"), record["active"], *record["textured"])
                     if element is not None)
    for record in notes.get("graphs", ()):
        if record["material"] is not None:
            pairs.extend((record["material"]["uid"], element) for element in (*record["nodes"], *record["active"]))
        pairs.extend((group["uid"], 0) for group in record["groups"])
    return " ".join(f"{uid} {node}" for uid, node in pairs)


def destination_uid(image):
    try:
        return image.session_uid & 0xFFFFFFFF
    except (AttributeError, ReferenceError):
        return None


def destination_revisions(image):
    return image.angelo_pixel_revision, image.angelo_source_revision


def destination_changed(image, record):
    try:
        return image is None or (record is not None and
                                 (record.refused or destination_revisions(image) != record.revisions))
    except ReferenceError:
        return True


def destination_results(images, evidence):
    """Whether each expected image has a current write, and whether any destination was edited."""
    evidence = evidence or {}
    changed = any(record.refused for record in evidence.values())
    written = []
    for image in images:
        uid = destination_uid(image)
        record = evidence.get(uid)
        edited = uid is None or destination_changed(image, record)
        changed |= edited
        written.append(record is not None and record.written and not edited)
    return written, changed


def put_back_written(images, snapshots, reload, evidence):
    """Restore only proven writes. Check again at each image, after any earlier restorations."""
    if evidence is None:
        return False
    backups = {destination_uid(image): pixels for image, pixels in snapshots}
    reload_ids = {destination_uid(image) for image in reload}
    restored = True
    for image in images:
        uid = destination_uid(image)
        record = evidence.get(uid)
        if record is None or not record.written:
            continue
        if destination_changed(image, record):
            restored = False
            continue
        try:
            if uid in reload_ids:
                restored &= reload_tiles(image)
            elif (uid in backups and len(image.pixels) == len(backups[uid])
                  and not destination_changed(image, record)):
                image.pixels.foreach_set(backups[uid])
                image.update()
                restored &= _pixels(image) == backups[uid]
            else:
                restored = False
        except (ReferenceError, RuntimeError, ValueError):
            restored = False
    return restored


def copy_name(image, taken):
    """A file name for the published copy of ``image``, unique among ``taken`` (which it joins)."""
    stem, suffix = bpy.path.clean_name(image.name) or "image", IMAGE_SUFFIXES.get(image.file_format, ".png")
    name, number = stem + suffix, 1
    while name.lower() in taken:
        number += 1
        name = "%s-%d%s" % (stem, number, suffix)
    taken.add(name.lower())
    return name


# UDIM images -------------------------------------------------------------------------------------------

def is_tiled(image):
    return image.source == 'TILED'


def check_tiles(image):
    """Every tile of a UDIM image must hold pixels within the job's bounds (Blender refuses an empty tile later)."""
    for tile in image.tiles:
        if tile.size[0] <= 0 or tile.size[1] <= 0:
            raise JobRequestError("Tile %d of the image %s has no pixels yet; fill or load it before baking"
                                  % (tile.number, image.name), code="VALIDATION")
        check_resolution(tile.size[0], tile.size[1], "tile %d of the image %s" % (tile.number, image.name))


def covered_tiles(target, image, explicit):
    """The tile numbers of ``image`` that ``target``'s faces lie in, sorted: the tiles a bake writes.

    Blender bakes with the mesh's active UV map and writes a face into every
    tile its UVs overlap. ``explicit`` is True when the request named the image
    (every face with a material bakes into it); otherwise only the faces of
    materials whose active node holds this image count.
    """
    import numpy
    mesh = target.data
    layer = mesh.uv_layers.active
    if layer is None or not mesh.polygons:
        return []
    uvs = numpy.empty(len(mesh.loops) * 2, dtype=numpy.float32)
    layer.uv.foreach_get("vector", uvs)
    starts = numpy.empty(len(mesh.polygons), dtype=numpy.int32)
    mesh.polygons.foreach_get("loop_start", starts)
    slots = numpy.empty(len(mesh.polygons), dtype=numpy.int32)
    mesh.polygons.foreach_get("material_index", slots)
    bakes_here = []
    for slot in target.material_slots:
        material = slot.material
        node = material.node_tree.nodes.active if material is not None and material.node_tree is not None else None
        bakes_here.append(material is not None and (explicit or (node is not None and getattr(node, "image", None) == image)))
    if not any(bakes_here):
        return []
    used = numpy.array(bakes_here, dtype=bool)[numpy.clip(slots, 0, len(bakes_here) - 1)]
    u, v = uvs[0::2], uvs[1::2]
    low_u, high_u = numpy.minimum.reduceat(u, starts)[used], numpy.maximum.reduceat(u, starts)[used]
    low_v, high_v = numpy.minimum.reduceat(v, starts)[used], numpy.maximum.reduceat(v, starts)[used]
    # A face touching a tile's edge without area in it does not count: the upper bound is exclusive.
    first_u, first_v = numpy.floor(low_u).astype(numpy.int64), numpy.floor(low_v).astype(numpy.int64)
    last_u = numpy.maximum(first_u, numpy.ceil(high_u - 1e-6).astype(numpy.int64) - 1)
    last_v = numpy.maximum(first_v, numpy.ceil(high_v - 1e-6).astype(numpy.int64) - 1)
    spans = numpy.unique(numpy.stack([first_u, last_u, first_v, last_v], axis=1), axis=0)
    numbers = set()
    for u0, u1, v0, v1 in spans.tolist():
        for column in range(max(u0, 0), min(u1, 9) + 1):
            for row in range(max(v0, 0), min(v1, 99) + 1):
                numbers.add(1001 + column + 10 * row)
    return sorted(numbers & {tile.number for tile in image.tiles})


def _tile_path(image, number):
    """The file one tile of a UDIM image is stored in, or None when its path names no tile."""
    path = tile_file_path(image.filepath, number)
    return None if path is None else located(path, image.library, bpy.path.abspath)


def restorable_tiles(image):
    """Whether a stopped bake's tiles can be put back: no unsaved changes, and a saved source for every tile."""
    if image.is_dirty:
        return False
    if len(image.packed_files) >= len(image.tiles):
        return True
    paths = [_tile_path(image, tile.number) for tile in image.tiles]
    return all(path is not None and os.path.isfile(path) for path in paths)


def reload_tiles(image):
    """Put a UDIM image back as it was saved: Blender reads every tile again from its file or packed data."""
    try:
        image.buffers_free()
    except ReferenceError:
        return False  # The image was removed meanwhile.
    return True


def tile_copy_names(image, taken):
    """``(path with Blender's <UDIM> mark, {tile number: file name})`` for the published copies of a UDIM image."""
    stem, suffix = bpy.path.clean_name(image.name) or "image", IMAGE_SUFFIXES.get(image.file_format, ".png")
    number = 1
    while any(("%s.%d%s" % (stem, tile.number, suffix)).lower() in taken for tile in image.tiles):
        number += 1
        stem = "%s-%d" % (bpy.path.clean_name(image.name) or "image", number)
    names = {tile.number: "%s.%d%s" % (stem, tile.number, suffix) for tile in image.tiles}
    taken.update(name.lower() for name in names.values())
    return "%s.<UDIM>%s" % (stem, suffix), names


def admit_tiles(target, image, *, explicit, tiles):
    """A UDIM image's tile sizes, after checking each and that the target's faces lie in one of them."""
    check_tiles(image)
    baked = covered_tiles(target, image, explicit=explicit)
    if not baked:
        raise JobRequestError("None of %s's faces lie in a tile of the image %s (its active UV map); move the UVs "
                              "into a tile or add that tile" % (target.name, image.name), code="VALIDATION")
    tiles[image.name] = {"baked": baked, "count": len(image.tiles)}
    return [tuple(tile.size) for tile in image.tiles]
