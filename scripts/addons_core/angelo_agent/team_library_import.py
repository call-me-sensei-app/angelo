# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-thread import of a checked team-library file into the bound scene or Media Studio.

The file has already passed ``team_library_files.inspect`` in a private
temporary folder that holds nothing else. Here, on Blender's main thread:

* **USD** admission reads one standalone Sdf layer before Blender opens a stage.
  Layer dependencies, clips, time samples, and volumes are refused. USDZ awaits
  a native package-only resolver and reader boundary.
* **Import** with Blender's own importers into a new collection under the
  scene's active one, with the options that keep the file self-contained: GLB
  packs its images and never writes scene extras, FBX uses embedded
  textures only, OBJ skips material libraries, USD never sets the frame range, scene units or
  world. The scene's frame rate, frame range, units and world are restored
  afterwards regardless (the FBX importer sets the frame rate from the file).
* **Scrub** what the import created: images that aren't packed (a path to a
  file outside the download, or a missing placeholder) are removed, a packed
  image's stored paths (its own and its packed entries') become bare names
  beside the document (``beside_document``), Text
  datablocks are removed, and scripted drivers are removed from every new
  datablock. Blender's script auto-run setting is never touched; nothing here
  executes code from the file.
* **Undo and read-back.** The native asset owner captures the live document before
  any writes, then publishes the imported state only after read-back and encoding.
  A failed import uses the owner’s checked restore. New objects carry their team
  item tag when the import comes from the library.

bpy is imported by this module; it runs only on the main thread.
"""

import hashlib
import math
import posixpath
import re
import sys
from pathlib import Path

import bpy

from . import live_windows, one_file_feedback
from .gltf_morph import import_options
from .object_bounds import InstanceFacts, states_own_box
from .team_library_files import IMAGE_FORMATS, ImportFailed, NotImported, Refused, extension, sniff
from .team_library_spec import ITEM_PROPERTY

MAX_LISTED = 50
_COLLECTIONS = ("objects", "meshes", "materials", "images", "textures", "node_groups", "actions", "armatures",
                "cameras", "lights", "curves", "shape_keys", "worlds", "collections", "texts", "grease_pencils",
                "lattices", "metaballs", "volumes", "pointclouds", "hair_curves", "speakers", "lightprobes", "cache_files")
_SCENE_SETTINGS = (("render", "fps"), ("render", "fps_base"), ("unit_settings", "system"),
                   ("unit_settings", "scale_length"), ("unit_settings", "length_unit"))
_USD_FORMATS = frozenset({"usdc", "usda"})
_USD_ASSET_METADATA = frozenset({"clips", "clipSets", "assetInfo", "colorConfiguration"})


def _ids():
    return {name: {int(item.session_uid): item for item in getattr(bpy.data, name, ())} for name in _COLLECTIONS}


def _new_ids(before):
    after = _ids()
    return {name: [item for pointer, item in after[name].items() if pointer not in before[name]] for name in _COLLECTIONS}


def _usd_spec_problem(spec, sdf):
    if _USD_ASSET_METADATA.intersection(spec.ListInfoKeys()):
        return "authors asset or value-clip metadata"
    if isinstance(spec, sdf.PrimSpec) and spec.typeName == "Volume":
        return "contains a volume with external backing"
    if isinstance(spec, sdf.AttributeSpec) and spec.typeName in (sdf.ValueTypeNames.Asset, sdf.ValueTypeNames.AssetArray):
        return "authors an asset-typed attribute"
    return ""


def check_usd(path, facts):
    """Admit a static, standalone layer without opening a stage or resolving any dependency."""
    fmt = facts["format"]
    if fmt == "usdz":
        raise one_file_feedback.refuse(Refused, one_file_feedback.USDZ)
    # Sdf selects the file format by extension. Inspect and import the same plain layer.
    if Path(path).suffix.lower() not in {".usd", "." + fmt}:
        raise Refused("The USD filename doesn't match its contents; use .usd or the matching layer extension.")
    try:
        from pxr import Sdf
    except ImportError:
        raise Refused("USD import isn't available in this build; ask for a GLB instead.") from None
    try:
        sdf_layer = Sdf.Layer.FindOrOpen(str(path))
        if sdf_layer is None:
            raise ValueError("missing layer")
        problems = []

        def visit(spec_path):
            if not problems:
                spec = sdf_layer.GetObjectAtPath(spec_path)
                if spec is not None:
                    problem = _usd_spec_problem(spec, Sdf)
                    if problem:
                        problems.append(problem)

        problem = _usd_spec_problem(sdf_layer.pseudoRoot, Sdf)
        if problem:
            problems.append(problem)
        elif sdf_layer.GetCompositionAssetDependencies():
            problems.append("names a separate composition layer")
        elif sdf_layer.ListAllTimeSamples():
            problems.append("contains time samples that can need the source after import")
        else:
            # Sdf visits authored specs, including inactive prims and unselected variants.
            sdf_layer.Traverse(Sdf.Path.absoluteRootPath, visit)
    except Exception:  # noqa: BLE001 - pxr errors can include local paths.
        raise Refused("This USD layer couldn't be checked; it wasn't imported.") from None
    if problems:
        raise Refused("This USD file %s; only static, self-contained USD files are imported." % problems[0])


def _view3d(window):
    area = next((a for a in live_windows.areas(window) if a.type == 'VIEW_3D'), None)
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
    if region is None:
        raise NotImported("Keep a 3D Viewport (or the Director preview) open to import into the scene.")
    return area, region


_OPERATORS = {"glb": ("import_scene", "gltf"), "fbx": ("import_scene", "fbx"), "obj": ("wm", "obj_import"),
              "usdc": ("wm", "usd_import"), "usda": ("wm", "usd_import"), "usdz": ("wm", "usd_import"),
              "stl": ("wm", "stl_import"), "ply": ("wm", "ply_import")}   # STL, PLY: attachments (attachment_import).


def importer_available(fmt):
    """Whether this build has the importer (a build without OBJ or USD support has no such operator)."""
    module, name = _OPERATORS[fmt]
    try:
        getattr(getattr(bpy.ops, module), name).get_rna_type()
    except (AttributeError, KeyError):
        return False
    return True


def _run_importer(fmt, path):
    path = str(path)
    if fmt == "glb":
        return bpy.ops.import_scene.gltf(filepath=path, import_pack_images=True, angelo_one_file=True,
                                         **import_options(path))
    if fmt == "fbx":
        from .fbx_import import import_fbx
        return import_fbx(path, textures="EMBEDDED")
    if fmt == "obj":
        return bpy.ops.wm.obj_import(filepath=path, angelo_single_file=True)
    if fmt == "stl":
        return bpy.ops.wm.stl_import(filepath=path)
    if fmt == "ply":
        return bpy.ops.wm.ply_import(filepath=path)
    if fmt == "usdz":
        raise one_file_feedback.refuse(Refused, one_file_feedback.USDZ)
    return bpy.ops.wm.usd_import(filepath=path, angelo_static_layer=True, set_frame_range=False)


def beside_document(image, name=None, *, digest=None):
    """Give each packed image a content-based Unpack destination beside the document."""
    entries = list(image.packed_files)
    if len(entries) == 1:
        digest = digest or hashlib.sha256(entries[0].packed_file.data).hexdigest()
    else:
        combined = hashlib.sha256()
        for entry in entries:
            combined.update(hashlib.sha256(entry.packed_file.data).digest())
        digest = combined.hexdigest()

    def bare(path):
        base = name or posixpath.basename(str(path).replace("\\", "/"))
        if not base:
            # Pathless FBX images can have Blender's numeric ID suffix after their extension.
            base = re.sub(r"\.\d{3,}$", "", image.name)
            if not posixpath.splitext(base)[1] and entries:
                try:
                    fmt = sniff(entries[0].packed_file.data[:16])
                except Refused:
                    fmt = None
                if fmt in IMAGE_FORMATS:
                    base += extension(fmt)
        stem, ext = posixpath.splitext(base)
        invalid = r"[\\/:*?\"<>|\x00-\x1f]"
        if getattr(image, "source", None) == 'TILED' and path == image.filepath_raw:
            # Blender expands these tokens to the packed entries' concrete tile names.
            stem = re.sub(r"<(?:UDIM|UVTILE)>|[\\/:*?\"<>|\x00-\x1f]",
                          lambda match: match[0] if len(match[0]) > 1 else "_", stem)
        else:
            stem = re.sub(invalid, "_", stem)
        return "//%s-%s%s" % (digest[:16], stem[:100] or "image", re.sub(invalid, "_", ext))

    raw = bare(image.filepath_raw)
    for entry in entries:
        entry.filepath = bare(entry.filepath)
    image.filepath_raw = raw


def _scrub(created, keep=()):
    """Remove what an untrusted import must not leave behind; returns the counts."""
    removed = {"unpacked_images": 0, "texts": 0, "scripted_drivers": 0}
    keep = {int(item.session_uid) for item in keep}
    for image in list(created["images"]):
        if image.packed_file is not None:
            beside_document(image)
        elif int(image.session_uid) not in keep and image.source in {'FILE', 'SEQUENCE', 'MOVIE', 'TILED'}:
            bpy.data.images.remove(image)
            removed["unpacked_images"] += 1
    for text in list(created["texts"]):
        bpy.data.texts.remove(text)
        removed["texts"] += 1
    for name in _COLLECTIONS:
        for item in created[name]:
            try:
                animation = getattr(item, "animation_data", None)
            except ReferenceError:
                continue
            if animation is None:
                continue
            for fcurve in [f for f in animation.drivers if f.driver.type == 'SCRIPTED']:
                animation.drivers.remove(fcurve)
                removed["scripted_drivers"] += 1
    return removed


def _rollback(created):
    ids = [item for name in _COLLECTIONS for item in created[name]]
    try:
        bpy.data.batch_remove(ids)
    except (ReferenceError, RuntimeError):
        pass


def _scene_state(scene):
    return ({key: getattr(getattr(scene, owner), key) for owner, key in _SCENE_SETTINGS},
            scene.frame_start, scene.frame_end, scene.world)


def _restore_scene(scene, state):
    settings, start, end, world = state
    changed = []
    for owner, key in _SCENE_SETTINGS:
        if getattr(getattr(scene, owner), key) != settings[key]:
            setattr(getattr(scene, owner), key, settings[key])
            changed.append(key)
    if (scene.frame_start, scene.frame_end) != (start, end):
        scene.frame_start, scene.frame_end = start, end
        changed.append("frame_range")
    if scene.world != world:
        scene.world = world
        changed.append("world")
    return changed


def require_import_undo():
    from . import blender_assets, edit_tool_hold
    from .refusal_codes import RefusalError

    if edit_tool_hold.running() or bpy.context.window_manager.is_interface_locked:
        raise NotImported("Finish the active operation before importing.")
    if bpy.context.mode != 'OBJECT':
        raise NotImported("Leave the active editing or sculpt mode before importing.")
    try:
        blender_assets.require_undo()
    except RefusalError as refusal:
        raise NotImported(str(refusal)) from None
    if bpy.context.preferences.edit.undo_memory_limit:
        raise one_file_feedback.refuse(NotImported, one_file_feedback.MEMORY)
    stack = getattr(bpy.context.window_manager, "undo_stack", None)
    step = stack.active if stack is not None and bpy.ops.ed.undo_history.poll() else None
    if step is None or step.is_substep:
        raise NotImported("Blender's Undo history isn't ready for an import.")


def _reference_image(path, title, collection, scene):
    image = bpy.data.images.load(str(path), check_existing=False)
    image.pack()
    if image.packed_file is None:
        raise RuntimeError("Blender didn't pack the reference image.")
    image.name = title[:60]
    empty = bpy.data.objects.new(title[:60], None)
    empty.empty_display_type = 'IMAGE'
    empty.data = image
    empty.empty_display_size = 2.0
    empty.location = scene.cursor.location
    empty.rotation_euler = (math.pi / 2, 0.0, 0.0)  # Facing -Y: the Front view, like a modeling reference.
    collection.objects.link(empty)
    return image


def import_into_scene(target, path, facts, item, *, prefix="Team · ", undo="Import “%s” from team library",
                      tag=ITEM_PROPERTY, handoff=None):
    """Import into the authorized window and return the read-back after native Undo publication."""
    from .attachment_refusal import without_paths
    from .blender_asset_commit import one_file
    from .scene_signature import scene_signature

    window = target.require_window()
    area, region = _view3d(window)
    title = (item.get("title") or "Team item").strip()[:60] or "Team item"
    fmt = facts["format"]
    is_model = facts["kind"] == "model"
    if fmt == "usdz":
        raise one_file_feedback.refuse(Refused, one_file_feedback.USDZ)
    if is_model and not importer_available(fmt):
        raise Refused("This build of Angelo can't import %s files; ask for the model as GLB or FBX."
                      % fmt.upper().replace("USDC", "USD").replace("USDA", "USD"))
    if fmt in _USD_FORMATS:
        check_usd(path, facts)
    if fmt == "glb" and any(hasattr(sys.modules.get(name), "glTF2ImportUserExtension")
                            for name in bpy.context.preferences.addons.keys()):
        raise one_file_feedback.refuse(Refused, one_file_feedback.EXTENSIONS)

    with bpy.context.temp_override(window=window, area=area, region=region):
        require_import_undo()
        target.require_context(bpy.context)
        bpy.context.view_layer.update()
        target.require_context(bpy.context)
        scene = bpy.context.scene
        signature, before, state = scene_signature(scene), _ids(), _scene_state(scene)

        def apply():
            from . import material_display_sync as display

            # The native transaction has opened since the preimage read. Resolve
            # the approved target again before touching its collections.
            target.require_context(bpy.context)
            scene, layer = bpy.context.scene, bpy.context.view_layer
            previous_collection = layer.active_layer_collection
            parent = previous_collection
            if parent != layer.layer_collection and any(
                    scene != other and parent.collection in other.collection.children_recursive
                    for other in bpy.data.scenes):
                parent = layer.layer_collection  # Adding to a shared collection would change other scenes too.
            materials = display.known()
            collection = bpy.data.collections.new(prefix + title)
            parent.collection.children.link(collection)
            layer.active_layer_collection = next(c for c in parent.children if c.collection == collection)
            if not is_model:
                _reference_image(path, title, collection, scene)
            elif _run_importer(fmt, path) != {'FINISHED'}:
                raise RuntimeError("Blender didn't finish importing this %s." % fmt.upper())
            target.require_context(bpy.context)
            scene, layer = bpy.context.scene, bpy.context.view_layer
            created = _new_ids(before)
            if fmt in _USD_FORMATS and (created["cache_files"] or created["volumes"]):
                raise RuntimeError("Blender produced USD data that needs its source.")
            removed = _scrub(created)
            restored = _restore_scene(scene, state)
            layer.active_layer_collection = previous_collection
            objects = list(collection.all_objects)
            if not objects:
                raise RuntimeError("The file contained no scene objects.")
            for obj in objects if tag else ():
                obj[tag] = item["id"]
            display.sync_added(materials)
            layer.update()
            target.require_context(bpy.context)
            return _scene_result(bpy.context.scene, bpy.context.view_layer, before, signature,
                                 collection, objects, item, tag, removed, restored)

        reader = "usd" if fmt in _USD_FORMATS else fmt if is_model else "image"
        try:
            return one_file(bpy.context, reader, undo % title, apply, target=target, handoff=handoff)
        except ImportFailed as error:
            message = without_paths(str(error), [(path, title or "the file"), (Path(path).parent, "the download folder")])
            raise ImportFailed(message[:500], scene_unchanged=error.scene_unchanged,
                               native_import=error.native_import) from error


def _scene_result(scene, layer, before, signature, collection, objects, item, tag, removed, restored):
    from .scene_signature import scene_diff, scene_signature

    counts = {}
    for obj in objects:
        counts[obj.type] = counts.get(obj.type, 0) + 1
    created = _new_ids(before)
    instances = InstanceFacts(layer.depsgraph)
    result = {"success": True, "scene_changed": True, **({"item_id": item["id"]} if tag else {}),
              "collection": collection.name, "object_count": len(objects), "types": counts,
              "objects": [_object_row(o, instances) for o in objects[:MAX_LISTED]],
              "materials": len(created["materials"]), "packed_images": len(created["images"]),
              "removed_for_safety": {k: v for k, v in removed.items() if v}, "blender_undoable": True,
              "changes": scene_diff(signature, scene_signature(scene))}
    if restored:
        result["scene_settings_kept"] = restored
    if len(objects) > MAX_LISTED:
        result["objects_truncated"] = True
    return result


def import_into_studio(path, item):
    """Copy a checked image into the local Media Studio library (no scene change)."""
    from . import studio
    library = studio.library()
    asset = library.import_image(Path(path), "")
    asset["prompt"] = (item.get("title") or "Team library image")[:200]
    library.update(asset)
    return {"success": True, "item_id": item["id"], "studio_asset_id": asset["id"], "scene_changed": False,
            "note": "A Media Studio asset now; pass it to angelo_studio_generate as a reference with source ASSET."}


def _object_row(obj, instances):
    """An imported object as the result states it: its dimensions, and ``instances`` for one that makes them; no
    dimensions for one that shows only instances (they would be its base data's, 0 or a curve's padded cage)."""
    from .scene_queries import object_handle
    row = {"name": obj.name[:128], "type": obj.type, "handle": object_handle(obj)}
    fact = instances.of(obj)
    if states_own_box(fact) and instances.own_box_known(obj):
        row["dimensions"] = [round(v, 4) for v in obj.dimensions]
    if fact is not None:
        row["instances"] = fact
    return row
