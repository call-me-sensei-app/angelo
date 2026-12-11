# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""RNA family scanners, provenance filters and RestrictBlend detection for ``write_roots_derived``.

Split from ``write_roots_derived`` to keep every module cleanly under 500 lines.
No ``bpy`` at import: host-testable with fake Blender objects.
"""

import os

from . import compositor_stack, grant_guard, owned_paths, script_confinement
from . import write_roots_named as named_paths
from . import write_roots_policy as policy
from .write_roots_named import (  # noqa: F401 - re-exported for write_roots_derived and tests
    _raw_to_folder_candidate,
    _resolve_longest_existing,
    _resolve_rna_folder,
)

_MAX_NODE_GROUP_DEPTH = 16
_PREFS_DERIVED_ATTRS = ("render_output_directory", "render_cache_directory", "texture_directory", "sound_directory")
_SIMPLE_COLLECTIONS = (
    ("images", "Image", ("filepath", "filepath_raw")),
    ("libraries", "Library", ("filepath",)),
    ("sounds", "Sound", ("filepath",)),
    ("movieclips", "MovieClip", ("filepath",)),
    ("cachefiles", "CacheFile", ("filepath",)),
    ("volumes", "Volume", ("filepath",)),
)
_SIMPLE_BY_FAMILY = {rna_type: (attr, props) for attr, rna_type, props in _SIMPLE_COLLECTIONS}
ALL_FAMILIES = (
    "RenderSettings", "CompositorNodeOutputFile", "SequenceEditor",
    "Image", "Library", "Sound", "MovieClip", "CacheFile", "Volume",
    "Caches", "CollectionExport",
)


def _agent_active():
    return (script_confinement.confined() or grant_guard.inside_agent_code()
            or script_confinement.agent_modal())


def is_restricted_data(bpy_module):
    """True when ``bpy.data`` is unavailable or Blender's ``_RestrictData`` proxy (add-on register)."""
    if bpy_module is None:
        return True
    data = getattr(bpy_module, "data", None)
    if data is None or type(data).__name__ == "_RestrictData":
        return True
    try:
        getattr(data, "filepath")
    except AttributeError:
        return True
    return False


def is_restricted_context(bpy_module):
    """True when ``bpy.context`` is unavailable or ``_RestrictContext`` without ``preferences``."""
    if bpy_module is None:
        return True
    ctx = getattr(bpy_module, "context", None)
    if ctx is None or type(ctx).__name__ == "_RestrictContext":
        return True
    return getattr(ctx, "preferences", None) is None


def owner_id(obj):
    if obj is None:
        return 0
    uid = getattr(obj, "session_uid", None)
    if isinstance(uid, int) and uid > 0:
        return uid
    return id(obj)


def _is_script_tagged(owner, struct_type=None, prop=None, *, checker=None):
    """True when ``owner`` or its ``(struct_type, prop)`` was authored by an agent script."""
    if checker is not None:
        return bool(checker(owner, struct_type, prop))
    if owner is None:
        return False
    guard = script_confinement._guard
    if guard is not None:
        originated = getattr(guard, "script_originated", None)
        if callable(originated):
            try:
                if originated(owner):
                    return True
            except (TypeError, ValueError, AttributeError):
                return True
        if struct_type and prop:
            script_set = getattr(guard, "script_set", None)
            if callable(script_set):
                try:
                    return bool(script_set(owner, str(struct_type), str(prop)))
                except (TypeError, ValueError, AttributeError):
                    return True
        return False
    return owned_paths.script_originated(owner) or (
        bool(struct_type and prop) and owned_paths.script_set(owner, str(struct_type), str(prop)))


def _is_strip_script_tagged(scene, strip, stype, prop, *, checker=None):
    """True when ``scene`` originated in a script or this specific ``strip``/``prop`` was agent-authored.

    Uses per-strip provenance (``guard.strip_script_set``), never scene-wide ``script_set``, so editing
    or adding Strip B never taints or clears Strip A, and agent-opened file-picker confirmations carry
    agent origin onto the affected strip only.
    """
    if checker is not None:
        return bool(checker(scene, None, None)) or bool(checker(strip, stype, prop))
    if scene is not None and _is_script_tagged(scene):
        return True
    guard = script_confinement._guard
    if guard is not None:
        strip_set = getattr(guard, "strip_script_set", None)
        if callable(strip_set):
            try:
                return bool(strip_set(strip, str(prop) if prop else None))
            except (TypeError, ValueError, AttributeError):
                return True
    if stype and prop:
        raw_prop = prop[6:] if str(prop).startswith("proxy.") else str(prop)
        for target in (scene, strip):
            if target is None:
                continue
            if owned_paths.script_set(target, str(stype), str(prop)) or (
                    raw_prop != str(prop) and owned_paths.script_set(target, str(stype), raw_prop)):
                return True
    return False


def _is_asset_library_script_tagged(item, raw, *, checker=None):
    """True when ``U.asset_libraries`` entry ``item`` was agent-added (OP1-01)."""
    if checker is not None:
        return bool(checker(item, "UserAssetLibrary", "path"))
    guard = script_confinement._guard
    if guard is not None:
        for attr in ("asset_library_script_set", "asset_library_script_added"):
            fn = getattr(guard, attr, None)
            if callable(fn):
                try:
                    return bool(fn(item))
                except TypeError:
                    try:
                        return bool(fn(raw))
                    except (TypeError, ValueError, AttributeError):
                        return True
                except (ValueError, AttributeError):
                    return True
    return False


def _id_base_filepath(owner, default_base, *, checker=None, platform=None):
    """Owning blend filepath for ``//`` on ``owner``: its library chain if linked, else ``default_base`` (OP1-21)."""
    lib = getattr(owner, "library", None) if owner is not None else None
    if lib is None:
        return default_base
    chain, seen, cur = [], set(), lib
    while cur is not None and id(cur) not in seen and len(chain) < 16:
        seen.add(id(cur))
        chain.append(cur)
        cur = getattr(cur, "library", None)
    base = default_base
    pm = policy._pathmod(policy._platform(platform))
    for ancestor in reversed(chain):
        if _is_script_tagged(ancestor, checker=checker) or _is_script_tagged(
                ancestor, "Library", "filepath", checker=checker):
            return ""
        raw_lib = getattr(ancestor, "filepath", "") or ""
        if not isinstance(raw_lib, str) or not raw_lib.strip():
            return ""
        text = raw_lib.strip()
        if text.startswith("//"):
            rest = text[2:]
            if not base or not rest or named_paths._unsafe_join_tail(rest):
                return ""
            base = pm.normpath(pm.join(pm.dirname(str(base)), rest))
        elif pm.isabs(text):
            base = pm.normpath(text)
        else:
            return ""
        if _is_script_made_file(base):
            return ""
    return base


def _is_script_made_file(path):
    if not path:
        return False
    guard = script_confinement._guard
    if guard is not None:
        # Document authorship is by file identity and path (`script_wrote`), never by content bytes:
        # a script saving a byte-identical backup copy of the person's .blend must not taint the original.
        checker = getattr(guard, "script_wrote", None)
        if not callable(checker):
            checker = getattr(guard, "script_made", None)
        if callable(checker):
            try:
                return bool(checker(os.fspath(path)))
            except (TypeError, ValueError):
                return True
    return owned_paths.script_made(path)


def _iter_output_file_nodes(scene, data):
    seen_trees = set()

    def walk(tree, owner_fallback, depth):
        if tree is None or depth > _MAX_NODE_GROUP_DEPTH:
            return
        tkey = owner_id(tree)
        if tkey in seen_trees:
            return
        seen_trees.add(tkey)
        owner = getattr(tree, "id_data", None) or owner_fallback or tree
        for node in getattr(tree, "nodes", ()) or ():
            if (getattr(node, "bl_idname", "") == "CompositorNodeOutputFile"
                    or getattr(node, "type", "") == "OUTPUT_FILE"):
                yield tree, owner, node
            nested = getattr(node, "node_tree", None)
            if nested is not None:
                yield from walk(nested, owner, depth + 1)

    if scene is not None:
        for tree in compositor_stack.groups(scene):
            yield from walk(tree, scene, 0)
        yield from walk(getattr(scene, "node_tree", None), scene, 0)
    if data is not None:
        for group in getattr(data, "node_groups", ()) or ():
            yield from walk(group, group, 0)


def _iter_point_caches(holder):
    seen = set()
    pc = getattr(holder, "point_cache", None)
    if pc is not None:
        seen.add(id(pc))
        yield pc
        for item in getattr(pc, "point_caches", ()) or ():
            if item is not None and id(item) not in seen:
                seen.add(id(item))
                yield item
    for item in getattr(holder, "point_caches", ()) or ():
        if item is not None and id(item) not in seen:
            seen.add(id(item))
            yield item


def _untagged_prop(owner, obj, rna_type, prop, *, is_dir=False, checker=None):
    value = getattr(obj, prop, "") if obj is not None else ""
    if isinstance(value, str) and value and not _is_script_tagged(owner, rna_type, prop, checker=checker):
        return (value, is_dir)
    return None


def _export_prop_value(props, prop):
    value = getattr(props, prop, "")
    if isinstance(value, str) and value:
        return value
    if hasattr(props, "__getitem__"):
        try:
            raw = props[prop]
        except (KeyError, TypeError, IndexError, AttributeError):
            return ""
        return raw if isinstance(raw, str) else ""
    return ""


def _iter_caches_family(data, checker, base_filepath="", platform=None):
    for scene in getattr(data, "scenes", ()) or ():
        if _is_script_tagged(scene, checker=checker):
            continue
        sbase = _id_base_filepath(scene, base_filepath, checker=checker, platform=platform)
        rbw = getattr(scene, "rigidbody_world", None)
        for idx, pc in enumerate(_iter_point_caches(rbw) if rbw is not None else ()):
            if hit := _untagged_prop(scene, pc, "PointCache", "filepath", is_dir=True, checker=checker):
                yield ("rbw", owner_id(scene), idx), hit[0], hit[1], sbase
    for obj in getattr(data, "objects", ()) or ():
        if _is_script_tagged(obj, checker=checker):
            continue
        oid = owner_id(obj)
        obase = _id_base_filepath(obj, base_filepath, checker=checker, platform=platform)
        for midx, mod in enumerate(getattr(obj, "modifiers", ()) or ()):
            mtype = getattr(mod, "type", "")
            if mtype == "FLUID":
                if hit := _untagged_prop(obj, getattr(mod, "domain_settings", None),
                                         "FluidDomainSettings", "cache_directory", is_dir=True, checker=checker):
                    yield ("fluid", oid, midx), hit[0], hit[1], obase
            elif mtype == "MESH_CACHE":
                if hit := _untagged_prop(obj, mod, "MeshCacheModifier", "filepath", checker=checker):
                    yield ("mcache", oid, midx), hit[0], hit[1], obase
            elif mtype == "MESH_SEQUENCE_CACHE":
                cf = getattr(mod, "cache_file", None)
                if cf is not None and not _is_script_tagged(cf, checker=checker):
                    cfbase = _id_base_filepath(cf, base_filepath, checker=checker, platform=platform)
                    if hit := _untagged_prop(cf, cf, "CacheFile", "filepath", checker=checker):
                        yield ("msc", oid, midx), hit[0], hit[1], cfbase
            elif mtype == "OCEAN":
                if hit := _untagged_prop(obj, mod, "OceanModifier", "filepath", is_dir=True, checker=checker):
                    yield ("ocean", oid, midx), hit[0], hit[1], obase
            elif mtype in ("NODES", "") and getattr(mod, "bake_directory", None):
                if hit := _untagged_prop(obj, mod, "NodesModifier", "bake_directory", is_dir=True, checker=checker):
                    yield ("nbake_dir", oid, midx), hit[0], hit[1], obase
            for sidx, surf in enumerate(getattr(getattr(mod, "canvas_settings", None), "canvas_surfaces", ()) or ()):
                if hit := _untagged_prop(obj, surf, "DynamicPaintSurface", "image_output_path",
                                         is_dir=True, checker=checker):
                    yield ("dp_img", oid, midx, sidx), hit[0], hit[1], obase
                for pidx, pc in enumerate(_iter_point_caches(surf)):
                    if hit := _untagged_prop(obj, pc, "PointCache", "filepath", is_dir=True, checker=checker):
                        yield ("dp_pc", oid, midx, sidx, pidx), hit[0], hit[1], obase
            for pidx, pc in enumerate(_iter_point_caches(mod)):
                if hit := _untagged_prop(obj, pc, "PointCache", "filepath", is_dir=True, checker=checker):
                    yield ("mpc", oid, midx, pidx), hit[0], hit[1], obase
            for bidx, bake in enumerate(getattr(mod, "bakes", ()) or ()):
                if hit := _untagged_prop(obj, bake, "NodesModifierBake", "directory", is_dir=True, checker=checker):
                    yield ("bake", oid, midx, bidx), hit[0], hit[1], obase
        for ps_idx, ps in enumerate(getattr(obj, "particle_systems", ()) or ()):
            for pidx, pc in enumerate(_iter_point_caches(ps)):
                if hit := _untagged_prop(obj, pc, "PointCache", "filepath", is_dir=True, checker=checker):
                    yield ("ps", oid, ps_idx, pidx), hit[0], hit[1], obase


def iter_family_entries(bpy_module, family, *, checker=None, base_filepath="", platform=None):
    """Yield ``(source_key, raw_path, is_dir, entry_base)`` for one RNA family in ``bpy.data``."""
    data = getattr(bpy_module, "data", None)
    if data is None:
        return
    if family in _SIMPLE_BY_FAMILY:
        attr, props = _SIMPLE_BY_FAMILY[family]
        for block in getattr(data, attr, ()) or ():
            if _is_script_tagged(block, checker=checker):
                continue
            if any(_is_script_tagged(block, family, prop, checker=checker) for prop in props):
                continue
            bbase = _id_base_filepath(block, base_filepath, checker=checker, platform=platform)
            for prop in props:
                value = getattr(block, prop, "")
                if isinstance(value, str) and value:
                    yield (family, owner_id(block), "filepath"), value, False, bbase
                    break
        return
    if family == "RenderSettings":
        for scene in getattr(data, "scenes", ()) or ():
            if _is_script_tagged(scene, checker=checker):
                continue
            sbase = _id_base_filepath(scene, base_filepath, checker=checker, platform=platform)
            render = getattr(scene, "render", None)
            if hit := _untagged_prop(scene, render, "RenderSettings", "filepath", checker=checker):
                yield ("RenderSettings", owner_id(scene), "filepath"), hit[0], hit[1], sbase
            if hit := _untagged_prop(scene, getattr(render, "bake", None), "BakeSettings", "filepath", checker=checker):
                yield ("BakeSettings", owner_id(scene), "filepath"), hit[0], hit[1], sbase
        return
    if family == "CompositorNodeOutputFile":
        seen = set()
        for src in [*(s for s in (getattr(data, "scenes", ()) or ()) if not _is_script_tagged(s, checker=checker)),
                    None]:
            triples = _iter_output_file_nodes(src, None) if src is not None else _iter_output_file_nodes(None, data)
            for tree, owner, node in triples:
                nkey = (owner_id(tree), getattr(node, "name", "") or id(node))
                if nkey in seen or _is_script_tagged(owner, checker=checker):
                    continue
                seen.add(nkey)
                if (_is_script_tagged(owner, "CompositorNodeOutputFile", "directory", checker=checker)
                        or _is_script_tagged(owner, "CompositorNodeOutputFile", "base_path", checker=checker)):
                    continue
                obase = _id_base_filepath(owner, base_filepath, checker=checker, platform=platform)
                for prop in ("directory", "base_path"):
                    value = getattr(node, prop, "")
                    if isinstance(value, str) and value:
                        yield ("comp", *nkey), value, True, obase
                        break
        return
    if family == "SequenceEditor":
        for scene in getattr(data, "scenes", ()) or ():
            if _is_script_tagged(scene, checker=checker):
                continue
            vse = getattr(scene, "sequence_editor", None)
            if vse is None:
                continue
            sid = owner_id(scene)
            sbase = _id_base_filepath(scene, base_filepath, checker=checker, platform=platform)
            for prop in ("cache_dir", "proxy_dir"):
                if hit := _untagged_prop(scene, vse, "SequenceEditor", prop, is_dir=True, checker=checker):
                    yield ("vse", sid, prop), hit[0], hit[1], sbase
            strips = getattr(vse, "strips_all", None)
            for sidx, strip in enumerate(strips if strips is not None else (getattr(vse, "sequences_all", ()) or ())):
                stype = getattr(getattr(strip, "bl_rna", None), "identifier", None) or "Strip"
                for prop, is_dir in (("filepath", False), ("directory", True)):
                    value = getattr(strip, prop, "")
                    if isinstance(value, str) and value and not _is_strip_script_tagged(
                            scene, strip, stype, prop, checker=checker):
                        yield ("strip", sid, sidx, prop), value, is_dir, sbase
                proxy = getattr(strip, "proxy", None)
                if proxy is not None:
                    for prop, is_dir in (("directory", True), ("filepath", False)):
                        value = getattr(proxy, prop, "")
                        if not isinstance(value, str) or not value:
                            continue
                        if _is_strip_script_tagged(scene, strip, "StripProxy", "proxy." + prop, checker=checker):
                            continue
                        if prop == "filepath" and _is_strip_script_tagged(
                                scene, strip, "StripProxy", "proxy.directory", checker=checker):
                            continue
                        yield ("strip_proxy", sid, sidx, prop), value, is_dir, sbase
        return
    if family == "Caches":
        yield from _iter_caches_family(data, checker, base_filepath=base_filepath, platform=platform)
        return
    if family == "CollectionExport":
        for col in getattr(data, "collections", ()) or ():
            if _is_script_tagged(col, checker=checker):
                continue
            if _is_script_tagged(col, "CollectionExport", "export_properties", checker=checker):
                continue
            cid = owner_id(col)
            cbase = _id_base_filepath(col, base_filepath, checker=checker, platform=platform)
            for eidx, exporter in enumerate(getattr(col, "exporters", ()) or ()):
                props = getattr(exporter, "export_properties", None)
                if props is None:
                    continue
                rna_type = getattr(getattr(props, "bl_rna", None), "identifier", None) or "CollectionExport"
                types = ("CollectionExport", "OperatorProperties", "IDPropertyWrapPtr", "PropertyGroup")
                if rna_type not in types:
                    types = (*types, rna_type)
                for prop, is_dir in (("filepath", False), ("directory", True)):
                    value = _export_prop_value(props, prop)
                    if value and not any(_is_script_tagged(col, stype, prop, checker=checker) for stype in types):
                        yield ("exp", cid, eidx, prop), value, is_dir, cbase


def iter_live_preferences(bpy_module, *, checker=None):
    """Yield ``(kind, raw_path)`` directly from current live Preferences (never script directories)."""
    if is_restricted_context(bpy_module):
        return
    filepaths = getattr(bpy_module.context.preferences, "filepaths", None)
    if filepaths is None:
        return
    for item in getattr(filepaths, "asset_libraries", ()) or ():
        raw = getattr(item, "path", "")
        if isinstance(raw, str) and raw and not _is_asset_library_script_tagged(item, raw, checker=checker):
            yield "library", raw
    for attr in _PREFS_DERIVED_ATTRS:
        raw = getattr(filepaths, attr, "")
        if isinstance(raw, str) and raw and not raw.startswith("//"):
            yield "derived", raw


def live_source_confirms_folder(bpy_module, kind, folder, *, base_filepath="", checker=None,
                                home=None, environ=None, platform=None, temp_dirs=()):
    """Delegate live confirmation to ``write_roots_derived`` (keeps module size <= 500 lines)."""
    from . import write_roots_derived
    return write_roots_derived._live_source_confirms_folder(
        bpy_module, kind, folder, base_filepath=base_filepath, checker=checker,
        home=home, environ=environ, platform=platform, temp_dirs=temp_dirs)
