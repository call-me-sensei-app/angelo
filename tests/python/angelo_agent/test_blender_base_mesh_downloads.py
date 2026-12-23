# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""On-demand Human Base Meshes in the real Blender app (headless, loopback mirror, no external network).

Verifies:
* ``fixed_folders`` registers ``base_meshes`` at startup and keeps it writable to Angelo after a script region;
* ``script_confinement_blender`` protects ``base_meshes`` as write-only so confined agent scripts cannot write into it;
* ``chosen_tools.pending_download_error`` guards Send before an optional mesh finishes downloading and kicks off the
  download;
* ``base_mesh_downloads`` streams from a local HTTP mirror, verifies size + SHA-256, caches the ``.blend``, and
  ``asset_start.place`` appends the full collection with its Multires modifier intact;
* tampering with a cached ``.blend`` causes ``asset_start.place`` to refuse loading it.

Run with: ``--background --factory-startup --disable-autoexec --python test_blender_base_mesh_downloads.py``
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

from functools import partial
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import tempfile
import threading
import traceback
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.mkdtemp(prefix="angelo-bm-downloads-qa-")))
OUT.mkdir(parents=True, exist_ok=True)
CACHE = OUT / "base_meshes_cache"
SERVER_DIR = OUT / "mirror"
SERVER_DIR.mkdir(parents=True, exist_ok=True)

os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
os.environ["ANGELO_STATE_DIR"] = str(OUT / "state")
os.environ["ANGELO_CONNECTIONS_DIR"] = str(OUT / "accounts")
os.environ["ANGELO_BASE_MESHES_DIR"] = str(CACHE)

import addon_utils  # noqa: E402
import bpy  # noqa: E402

REPORT = {"success": False, "checks": {}, "details": {}}


def check(name, ok, detail=None):
    REPORT["checks"][name] = bool(ok)
    if detail is not None or not ok:
        REPORT["details"][name] = detail


def make_fixture_blend(dest):
    """Build a small valid collection .blend carrying a Multires level-2 body and eyes."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    col = bpy.data.collections.new("Body Female - Realistic")
    bpy.context.scene.collection.children.link(col)

    bpy.ops.mesh.primitive_cube_add(size=1.6, location=(0.0, 0.0, 0.0))
    body = bpy.context.active_object
    body.name = "GEO-body_female_realistic"
    mr = body.modifiers.new("Multires", "MULTIRES")
    bpy.ops.object.multires_subdivide(modifier=mr.name, mode='CATMULL_CLARK')
    bpy.ops.object.multires_subdivide(modifier=mr.name, mode='CATMULL_CLARK')
    for c in list(body.users_collection):
        c.objects.unlink(body)
    col.objects.link(body)

    for suffix, x in (("L", 0.03), ("R", -0.03)):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=8, ring_count=6, radius=0.015, location=(x, -0.09, 0.71))
        eye = bpy.context.active_object
        eye.name = "GEO-body_female_realistic.eye.%s" % suffix
        eye.parent = body
        for c in list(eye.users_collection):
            c.objects.unlink(eye)
        col.objects.link(eye)

    bpy.data.libraries.write(str(dest), {col}, path_remap="NONE", fake_user=False, compress=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    data = dest.read_bytes()
    return len(data), hashlib.sha256(data).hexdigest()


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


def main():
    fixture_file = SERVER_DIR / "body_female_realistic.blend"
    size, digest = make_fixture_blend(fixture_file)

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(SERVER_DIR)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ["ANGELO_BASE_MESHES_URL"] = "http://127.0.0.1:%d" % server.server_address[1]

    try:
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
        from angelo_agent import (asset_start, base_mesh_downloads as bmd, chosen_tools as ct,
                                  fixed_folders, human_base_meshes as hbm, owned_paths,
                                  script_confinement, script_confinement_blender, script_errors)

        # 1. Fixed folder registered at startup and write-only against confined scripts.
        check("base_meshes_registered_at_startup",
              fixed_folders.at_startup.get("base_meshes") == CACHE and fixed_folders.registered(CACHE),
              str(fixed_folders.at_startup.get("base_meshes")))
        _, write_only, _, _ = script_confinement_blender.app_folders(bpy)
        check("base_meshes_in_confinement_write_only", str(CACHE) in write_only, write_only)

        # Run a confined script attempting to write into base_meshes cache: must be refused.
        from confinement_attacks_admit import admit
        attack = "from pathlib import Path\nPath(TARGET).write_text('pwn')\nresult = 'wrote'"
        admit("base-mesh-cache", attack)
        probe_file = CACHE / "script-attempt.blend"
        CACHE.mkdir(parents=True, exist_ok=True)
        refused = None
        try:
            script_confinement.run_confined(
                attack, {"__name__": "__angelo_script__", "bpy": bpy, "TARGET": str(probe_file)},
                None, "base-mesh-cache", finish=lambda ns: script_errors.read_back(ns.get("result")))
        except script_confinement.ScriptConfined as err:
            refused = script_confinement.reason_of(err)
        check("confined_script_cannot_write_base_meshes_cache", refused is not None and not probe_file.exists(), refused)
        check("angelo_still_may_write_base_meshes_after_script", owned_paths.may_write(CACHE / "ok.blend"))

        # 2. Patch the optional row to the generated fixture's size + sha256 and run full download + place.
        bmd.reset()
        real_row = dict(hbm.find("Body Female - Realistic"))
        patched_row = dict(real_row, bytes=size, sha256=digest)

        orig_find = hbm.find

        def fake_find(name):
            found = orig_find(name)
            return patched_row if found is not None and found["name"] == patched_row["name"] else found

        with mock.patch.object(hbm, "find", side_effect=fake_find):
            check("initial_status_is_remote", bmd.status("Body Female - Realistic")["phase"] == "remote")
            # Placing before download raises a clean ValueError.
            before_err = ""
            try:
                asset_start.asset_path(patched_row)
            except ValueError as err:
                before_err = str(err)
            check("uncached_asset_path_refuses_cleanly", "Base meshes menu" in before_err, before_err)

            # Send guard starts the download and refuses Send while in progress (or completes immediately on loopback).
            guard_msg = ct.pending_download_error([{"tool": "base_mesh", "option": "Body Female - Realistic"}])
            final = bmd.wait("Body Female - Realistic", timeout=15)
            check("loopback_download_completes_verified", final["phase"] == "ready" and final["done"] == size, final)
            check("send_guard_clears_once_cached",
                  ct.pending_download_error([{"tool": "base_mesh", "option": "Body Female - Realistic"}]) is None)
            check("send_guard_text_clean_if_returned", guard_msg is None or "Still downloading" in guard_msg, guard_msg)

            class Sink:
                def __init__(self):
                    self.tracked = []
                def track(self, block):
                    self.tracked.append(block)
                def link(self, obj):
                    bpy.context.scene.collection.objects.link(obj)

            collections_before = set(bpy.data.collections)
            objects, main, facts = asset_start.place("Body Female - Realistic", Sink())
            mr_levels = [m.total_levels for m in main.modifiers if m.type == "MULTIRES"]
            check("placed_optional_mesh_with_multires_intact",
                  len(objects) == 3 and main.name == "GEO-body_female_realistic"
                  and mr_levels == [2] and main.get(hbm.PROPERTY) == "Body Female - Realistic"
                  and set(bpy.data.collections) == collections_before,
                  {"objects": [o.name for o in objects], "mr_levels": mr_levels, "facts": facts})

            # 3. Tampering with the cached file causes asset_start.asset_path to refuse loading it.
            cached_file = CACHE / patched_row["file"]
            cached_file.write_bytes(b"T" * size)
            tamper_refused = False
            try:
                asset_start.asset_path(patched_row)
            except ValueError:
                tamper_refused = True
            check("tampered_cache_file_refused_on_load", tamper_refused)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(CACHE, ignore_errors=True)
        shutil.rmtree(SERVER_DIR, ignore_errors=True)


try:
    main()
    REPORT["success"] = bool(REPORT["checks"]) and all(REPORT["checks"].values())
except Exception:   # noqa: BLE001
    REPORT["error"] = traceback.format_exc()

(OUT / "base-mesh-downloads.json").write_text(json.dumps(REPORT, indent=2, default=str), encoding="utf-8")
print(json.dumps(REPORT, default=str)[:4000], flush=True)
if REPORT["success"]:
    print("ANGELO_BASE_MESH_DOWNLOADS_TEST_OK", flush=True)
sys.exit(0 if REPORT["success"] else 1)
