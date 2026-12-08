# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Save Version, New Collection and Solo Collection (doc/angelo/helpers.rst)."""

import json
import os
import re
import stat
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import bpy

from . import helpers_scene as scene_data, helpers_spec as spec, nofollow
from .helpers_spec import HelperError
from .rna_fields import property_declarations

SOLO_KEY = "angelo_solo_collections"
PATH_TOKEN = re.compile(r"\{\{|\}\}|\{([^{}:]+)(?::([^{}]*))?\}")
WORKING_FILE_TOKENS = frozenset({"blend_name", "blend_dir"})


def _folder_identity(folder):
    """Check the destination itself, including Windows junctions, before following any child path."""
    entry = folder.lstat()
    reparse_point = getattr(entry, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if reparse_point or not stat.S_ISDIR(entry.st_mode) or folder.resolve().parent != folder.parent:
        raise HelperError("save_version_folder")
    return entry.st_dev, entry.st_ino


def _check_folder(folder, expected):
    if _folder_identity(folder) != expected:
        raise HelperError("save_version_folder")


@contextmanager
def _open_folder(folder, identity):
    # POSIX file operations can address children of the validated directory even during a rename.
    # Blender's save API still takes its absolute path. Windows checks the path at each boundary.
    descriptor = None
    try:
        if os.open in os.supports_dir_fd:
            descriptor = nofollow.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            opened = os.fstat(descriptor)
            if (opened.st_dev, opened.st_ino) != identity:
                raise HelperError("save_version_folder")
        yield descriptor
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _save_finished(save, path, *, invoke=False, **options):
    try:
        call_context = ("INVOKE_DEFAULT",) if invoke else ()
        status = save(*call_context, filepath=str(path), **options)
    except (OSError, RuntimeError) as error:
        raise HelperError("save_version_failed", name=path.name) from error
    if invoke and status & {"INTERFACE", "RUNNING_MODAL"}:
        raise HelperError("save_version_confirm")
    if status != {"FINISHED"}:
        raise HelperError("save_version_failed", name=path.name)


def _paths_outside_native_remap():
    # Blender's BPath walk handles dependency IDs and most external caches.
    # It omits these settings in scenes, compositor trees and layered caches.
    for scene in bpy.data.scenes:
        if scene.library is None:
            yield scene.render, "filepath"
            if scene.rigidbody_world is not None:
                cache = scene.rigidbody_world.point_cache
                if cache is not None and cache.use_external:
                    yield cache, "filepath"
    for tree in bpy.data.node_groups:
        if tree.library is None and tree.bl_idname == "CompositorNodeTree":
            for node in tree.nodes:
                if node.type == "OUTPUT_FILE":
                    yield node, "directory"
    for cache in bpy.data.cache_files:
        if cache.library is None:
            for layer in cache.layers:
                yield layer, "filepath"
    for obj in bpy.data.objects:
        if obj.library is not None:
            continue
        for modifier in obj.modifiers:
            if modifier.type == "NODES":
                yield modifier, "bake_directory"
                for bake in modifier.bakes:
                    if bake.use_custom_path:
                        yield bake, "directory"
            elif modifier.type == "DYNAMIC_PAINT" and modifier.canvas_settings is not None:
                for surface in modifier.canvas_settings.canvas_surfaces:
                    yield surface, "image_output_path"
                    if surface.point_cache is not None and surface.point_cache.use_external:
                        yield surface.point_cache, "filepath"


def _project_variables():
    project = bpy.data.project
    return {var.name: var for var in project.variables} if project is not None else {}


def _template_starts_relative(value, project_variables):
    """A path variable can supply the leading slashes that Blender resolves after expansion."""
    prefix, previous = "", 0
    for token in PATH_TOKEN.finditer(value):
        prefix += value[previous:token.start()]
        if len(prefix) >= 2:
            return prefix.startswith("//")
        name = token[1]
        variable = project_variables.get(name)
        if (variable is None or name in {"project_name", "project_root"} or
                variable.type != "STRING" or token[2] is not None):
            return False
        if variable.subtype == "FILEPATH":
            prefix += variable.value
        elif variable.value:
            return False   # Blender sanitizes slashes in a plain string variable.
        if len(prefix) >= 2:
            return prefix.startswith("//")
        previous = token.end()
    return (prefix + value[previous:]).startswith("//")


def _version_path(value, working, template, project_variables):
    start = str(working.parent)
    if template:
        escape = bpy.path.template_escape
        directory = escape(os.path.join(start, ""))
        name = escape(working.stem)
        replacements = {"blend_name": name, "blend_name_lib": name,
                        "blend_dir": directory, "blend_dir_lib": directory}
        # Blender adds project variables first, and keeps that binding even if a
        # built-in has the same name. The copy is still in the same project.
        start = escape(start)
        value = PATH_TOKEN.sub(lambda token: replacements.get(token[1], token[0])
                               if token[2] is None and token[1] not in project_variables else token[0], value)
        if not value.startswith("//") and _template_starts_relative(value, project_variables):
            # Keep the expanded slashes inside an absolute path, even at a drive root.
            return os.path.join(start, ".") + os.sep + value
    return bpy.path.abspath(value, start=start)


def _check_linked_bakes(project_variables):
    # Local paths can be changed for the copy. A linked bake's _lib variables
    # are already stable, but its global file variables would follow the copy.
    changing = WORKING_FILE_TOKENS - project_variables.keys()
    for obj in bpy.data.objects:
        if obj.library is None:
            continue
        for modifier in obj.modifiers:
            if modifier.type != "NODES":
                continue
            for bake in modifier.bakes:
                target = modifier.bake_target if bake.bake_target == "INHERIT" else bake.bake_target
                if target != "DISK":
                    continue
                path = bake.directory if bake.use_custom_path else modifier.bake_directory
                if any(token[1] in changing and token[2] is None for token in PATH_TOKEN.finditer(path)):
                    raise HelperError("save_version_linked_bake", name=obj.name, path=path)


@contextmanager
def _absolute_extra_paths(working, project_variables):
    """Keep explicit paths valid in the copy and restore the open file's settings."""
    values = []
    for owner, prop in _paths_outside_native_remap():
        value = getattr(owner, prop)
        absolute = _version_path(value, working, property_declarations(owner.bl_rna)[prop].is_path_supports_templates,
                                 project_variables)
        if absolute != value:
            values.append((owner, prop, value, absolute))
    changed = []
    try:
        for owner, prop, value, absolute in values:
            try:
                setattr(owner, prop, absolute)
            except (AttributeError, RuntimeError, TypeError, ValueError) as error:
                raise HelperError("save_version_relative_path", path=value) from error
            changed.append((owner, prop, value))
            if getattr(owner, prop) != absolute:
                raise HelperError("save_version_relative_path", path=value)
        yield
    finally:
        for owner, prop, value in reversed(changed):
            setattr(owner, prop, value)


def save_version(filepath=None, *, invoke=False, save=None, save_copy=None):
    """Save in place, then publish a complete, path-remapped copy beside the working file."""
    from . import helpers_save_continue
    filepath = filepath or bpy.data.filepath
    if not filepath:
        raise HelperError("save_version_unsaved", code="NOT_SAVED")
    if invoke and bpy.data.colorspace.is_failed_opencolorio_config:
        # A project configuration that failed to load stays failed after every save (IMB_colormanagement_file_save_post
        # keeps it), so Blender's Save would ask every time and Save Version could never finish: say what clears it,
        # before anything is written. A missing view or color space alone clears with one approved save: Blender's
        # own two-step flow below handles it.
        raise HelperError("save_version_color_config")
    _check_linked_bakes(_project_variables())
    working = Path(filepath)
    versions, identity = _versions_folder(working)
    before_question = getattr(bpy.context.window_manager, "angelo_save_question", 0)
    # Never Blender's prompt about unsaved images: its "save the blend alone" answer leaves them unsaved, so the prompt
    # would return on every Save Version and the copy never follow (review r6). Unsaved images follow Preferences > Save
    # & Load > Save Modified Images as in a scripted save (Always saves them); File > Save still asks.
    direct = (working, versions, identity, filepath, save_copy) if save is None else None
    with helpers_save_continue.capture_direct(working, direct) as captured:
        try:
            _save_finished(save or bpy.ops.wm.save_mainfile, working, invoke=invoke)
        except HelperError as error:
            if str(error) == "save_version_confirm":   # Blender asks first: the copy follows (helpers_save_continue).
                helpers_save_continue.wait_for_save(working, before_question)
            raise
    if captured is not None and captured["done"]:
        if captured["error"] is not None:
            raise captured["error"]
        return captured["receipt"]
    return _publish(working, versions, identity, filepath, save_copy)


def _versions_folder(working):
    versions = working.parent.resolve() / spec.versions_folder(working.stem)
    try:
        versions.mkdir()
    except FileExistsError:
        pass
    return versions, _folder_identity(versions)


def publish_version(filepath, save_copy=None):
    """Keep the numbered copy of a working file Blender has just saved, without saving it again (Save Version after
    the approved save of its own question; a second working write would replace the original's .blend1 backup)."""
    working = Path(filepath)
    if Path(bpy.data.filepath) != working:
        raise HelperError("save_version_failed", name=working.name)
    _check_linked_bakes(_project_variables())
    versions, identity = _versions_folder(working)
    return _publish(working, versions, identity, filepath, save_copy)


def _write_copy(temporary, working_name, save_copy=None):
    """Write the copy from the exact saved state without firing save handlers when C provides it (review r9 MUST 4)."""
    if save_copy is None:
        try:
            from _bpy import _angelo_saved
        except ImportError:
            _angelo_saved = None
        if _angelo_saved is not None and hasattr(_angelo_saved, "write_version_copy"):
            try:
                _angelo_saved.write_version_copy(str(temporary))
            except (OSError, RuntimeError) as error:
                raise HelperError("save_version_failed", name=working_name) from error
            return
    _save_finished(save_copy or bpy.ops.wm.save_as_mainfile, temporary, copy=True, relative_remap=True)


def _publish(working, versions, identity, filepath, save_copy):
    _check_folder(versions, identity)
    with _open_folder(versions, identity) as directory:
        # Reserving the temporary name in this directory gives Blender the final relative path base.
        temporary = versions / f".angelo-version-{uuid4().hex}.blend"
        name = temporary.name if directory is not None else temporary
        descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        cleanup_error = None
        try:
            os.close(descriptor)
            _check_folder(versions, identity)
            with _absolute_extra_paths(working, _project_variables()):
                _write_copy(temporary, working.name, save_copy)
            _check_folder(versions, identity)
            saved = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISREG(saved.st_mode) or not saved.st_size:
                raise HelperError("save_version_failed", name=working.name)
            while True:
                names = os.listdir(directory if directory is not None else versions)
                target = versions / spec.version_name(working.stem, names)
                _check_folder(versions, identity)
                # Publication and the no-overwrite check are one filesystem operation.
                try:
                    if directory is not None:
                        os.link(name, target.name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                    else:
                        os.link(temporary, target)
                except FileExistsError:
                    continue
                break
        finally:
            # Blender may leave its own @ file on failure or rotate the reserved name to .blend1.
            try:
                if directory is None:
                    _check_folder(versions, identity)
                for suffix in ("", "@", "1"):
                    try:
                        os.unlink(str(name) + suffix, dir_fd=directory)
                    except FileNotFoundError:
                        pass
            except (OSError, HelperError) as error:
                cleanup_error = str(error)
        receipt = {"saved": filepath, "version": str(target)}
        if cleanup_error is not None:
            receipt["cleanup_error"] = cleanup_error
        return receipt


def _scene_collections(scene):
    return {scene.collection, *scene.collection.children_recursive}


def _check_collection_users(scene, affected):
    # A collection used as data supplies its entire subtree. Follow direct
    # collection parents, including parents outside the current Scene tree.
    parents = defaultdict(set)
    for parent in bpy.data.collections:
        for child in parent.children:
            parents[child].add(parent)
    upstream, pending = set(affected), list(affected)
    while pending:
        for parent in parents[pending.pop()] - upstream:
            upstream.add(parent)
            pending.append(parent)

    # The Scene has structural links in its root and a weak link per layer
    # occurrence. Additional links include physics, line sets and scene data.
    structural = Counter(scene.collection.children)
    structural[scene.collection] += 1
    structural.update(item.collection for layer in scene.view_layers for item, _path in _walk(layer.layer_collection))
    users = bpy.data.user_map(subset=upstream)
    for collection in sorted(upstream, key=lambda item: item.name):
        for user in sorted(users[collection], key=lambda item: item.name):
            if user == scene and user.user_of_id(collection) <= structural[collection]:
                continue
            if user in parents[collection] and user.user_of_id(collection) == 1:
                continue
            raise HelperError("collect_dependency", name=collection.name, dependent=user.name)


def collect_plan(context, objects, active=None):
    """Resolve every membership the move would change and validate its owner."""
    if not objects:
        raise HelperError("collect_no_objects")
    scene_data.require_scene_objects(context, objects)
    lead = active if active in objects else objects[0]
    scene = context.scene
    in_scene = _scene_collections(scene)
    sources = {obj: [owner for owner in obj.users_collection if owner in in_scene] for obj in objects}
    for obj, owners in sources.items():
        if not owners:
            raise HelperError("object_not_in_scene", name=obj.name)
    parent = next(iter(sources[lead]), scene.collection)
    layer_collection = context.view_layer.active_layer_collection.collection
    if layer_collection in sources[lead]:
        parent = layer_collection
    affected = {parent, *(owner for owners in sources.values() for owner in owners)}
    if scene.collection in affected:
        scene_data.require_local(scene)
    for owner in affected:
        scene_data.require_local(owner)
        if owner.importer is not None:
            raise HelperError("collect_imported", name=owner.name)
    for other in bpy.data.scenes:
        if other != scene:
            shared = affected & _scene_collections(other)
            if shared:
                raise HelperError("collect_shared", name=min(owner.name for owner in shared))
    _check_collection_users(scene, affected)
    return lead, parent, sources


def collect(context, objects, active=None, name=""):
    lead, parent, sources = collect_plan(context, list(objects), active)
    collection = bpy.data.collections.new(name or lead.name)
    removed = []
    try:
        parent.children.link(collection)
        for obj in sources:
            collection.objects.link(obj)
        for obj, owners in sources.items():
            for owner in owners:
                owner.objects.unlink(obj)
                removed.append((owner, obj))
    except Exception:
        for owner, obj in reversed(removed):
            owner.objects.link(obj)
        bpy.data.collections.remove(collection)
        raise
    return {"collection": collection.name, "parent": parent.name, "objects": sorted(obj.name for obj in sources)}


def _walk(layer, path=()):
    """Each LayerCollection and its ancestor occurrences, including the root."""
    yield layer, path
    for child in layer.children:
        yield from _walk(child, (*path, layer))


def _identity(item, path):
    # The root is implied by the ViewLayer storing this record. A Collection can occur under two parents.
    return tuple(layer.collection for layer in (*path, item)[1:])


def _legacy_hidden(context):
    return json.loads(context.scene.get(SOLO_KEY, "{}")).get(context.view_layer.name)


def soloed(context):
    """The visibility changes live with the ViewLayer through Undo, save/load and renames."""
    return SOLO_KEY in context.view_layer or _legacy_hidden(context) is not None


def solo_target(context, layers, collection=None):
    layer = context.view_layer
    obj = context.active_object
    matches = [item for item, path in layers if path and item.is_visible and
               (item.collection == collection if collection is not None else
                obj is not None and item.collection.objects.get(obj.name) == obj)]
    if not matches:
        raise HelperError("solo_no_collection")
    active = layer.active_layer_collection
    return active if active in matches else matches[0]


def solo_available(context):
    if not soloed(context):
        solo_target(context, _walk(context.view_layer.layer_collection))


def _restore_solo(context, layers):
    layer = context.view_layer
    if SOLO_KEY in layer:
        stored = layer[SOLO_KEY]
        hidden = {tuple(path.values()) for path in stored["collections"].values()}
        shown = []
        for item, path in layers:
            if _identity(item, path) in hidden:
                item.hide_viewport = False
                shown.append(item.name)
        for obj in stored["objects"].values():
            if obj is not None and layer.objects.get(obj.name) == obj:
                obj.hide_set(False, view_layer=layer)
        del layer[SOLO_KEY]
        return shown

    # Older files only stored names. Restore the recorded legacy entry once.
    stored = json.loads(context.scene[SOLO_KEY])
    hidden = stored.pop(layer.name)
    shown = []
    for item, path in layers:
        if path and item.name in hidden:
            item.hide_viewport = False
            shown.append(item.name)
    if stored:
        context.scene[SOLO_KEY] = json.dumps(stored)
    else:
        del context.scene[SOLO_KEY]
    return shown


def solo(context, collection=None):
    """Hide other branches and the ancestors' direct objects, or restore just those visibility changes."""
    layer = context.view_layer
    layers = list(_walk(layer.layer_collection))
    if soloed(context):
        return {"solo": None, "shown": sorted(_restore_solo(context, layers))}

    target = solo_target(context, layers, collection)
    parents = set(next(path for item, path in layers if item == target))
    subtree = list(_walk(target))
    keep = parents | {item for item, _ in subtree}
    hidden = [(item, path) for item, path in layers if path and path[-1] in parents and
              item not in keep and not item.hide_viewport and not item.exclude]
    visible_inside = {obj for item, _ in subtree if item.is_visible for obj in item.collection.objects}
    direct = {obj for item in parents for obj in item.collection.objects}
    with context.temp_override(area=None, region=None):
        objects = [obj for obj in direct - visible_inside if obj.visible_get(view_layer=layer)]

    # ID properties hold Blender ID references. Ordered ancestor paths distinguish shared collection occurrences.
    layer[SOLO_KEY] = {
        "collections": {str(i): {str(j): owner for j, owner in enumerate(_identity(item, path))}
                        for i, (item, path) in enumerate(hidden)},
        "objects": {str(i): obj for i, obj in enumerate(objects)},
    }
    for obj in objects:
        obj.hide_set(True, view_layer=layer)
    for item, _ in hidden:
        item.hide_viewport = True
    return {"solo": target.name, "hidden": sorted(item.name for item, _ in hidden)}
