# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Durable MaterialX v1.39 Interchange importer for Unreal Engine 5.8/5.9 (Substrate-aware).

Runs on save/re-import ONLY (never during live slider drags). Reads the ``<asset>_mtlx/angelo_mtlx_manifest.json``
sidecar written by Angelo and imports validated ``.mtlx`` files via ``UInterchangeManager`` into
``<package_dir>/Materials/Angelo/`` so Angelo owns the generated parent materials while artist Material Instances
and overrides remain untouched.
"""

import json
import os

import unreal


def manifest_path_for(source_glb):
    if not source_glb:
        return ""
    stem = os.path.splitext(source_glb)[0]
    return os.path.join(stem + "_mtlx", "angelo_mtlx_manifest.json")


def import_sidecars(asset_package, source_glb):
    """Import any validated ``.mtlx`` sidecars beside ``source_glb`` via Interchange; returns imported count."""
    mpath = manifest_path_for(source_glb)
    if not mpath or not os.path.isfile(mpath):
        return 0
    try:
        with open(mpath, encoding="utf-8") as handle:
            manifest = json.load(handle)
    except Exception:
        return 0
    materials = manifest.get("materials") or {}
    if not isinstance(materials, dict) or not materials:
        return 0
    dest_path = asset_package.rsplit("/", 1)[0] + "/Materials/Angelo"
    mtlx_dir = os.path.dirname(mpath)
    manager_cls = getattr(unreal, "InterchangeManager", None)
    if manager_cls is None:
        return 0
    manager = manager_cls.get_interchange_manager_scripted()
    imported = 0
    for entry in materials.values():
        if not isinstance(entry, dict) or entry.get("skipped_user_edited"):
            continue
        fname = str(entry.get("file") or "")
        if not fname.endswith(".mtlx"):
            continue
        full_mtlx = os.path.join(mtlx_dir, fname)
        if not os.path.isfile(full_mtlx):
            continue
        try:
            source_data = manager_cls.create_source_data(full_mtlx)
            params = unreal.ImportAssetParameters()
            params.set_editor_property("is_automated", True)
            params.set_editor_property("replace_existing", True)
            ok = manager.import_asset(dest_path, source_data, params)
            if ok:
                imported += 1
        except Exception as err:
            unreal.log_warning("Angelo Link: MaterialX import skipped for %s (%s)" % (fname, err))
    if imported:
        unreal.log("Angelo Link: imported %d MaterialX parent material(s) into %s." % (imported, dest_path))
    return imported
