# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Download the FBX corpus (``fbx_corpus.json``) and check each file's sha256.

    python3 -I fetch_fbx_corpus.py DEST            # DEST becomes ANGELO_QA_FBX_CORPUS
    python3 -I fetch_fbx_corpus.py DEST --record   # first download: record each file's size and sha256

Every file comes from a repository pinned to a commit, so the bytes never change; a hash mismatch or a file that
isn't an FBX (an LFS pointer, an error page) stops the run. Third-party files, never committed. Standard library
only (the downloads are data and nothing in them is run); the HTTPS context is the physics e2e's.
"""

import argparse
import hashlib
import importlib.util
import json
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "fbx_corpus.json"
RAW = "https://raw.githubusercontent.com/%s/%s/%s"


def _physics_fetch():
    spec = importlib.util.spec_from_file_location(
        "fetch_heldout_assets", HERE.parent / "godot_physics_e2e" / "fetch_heldout_assets.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def local_name(item):
    """The cached file's name: source prefix and the path's last part, spaces kept (``three.js-Samba Dancing.fbx``)."""
    return "%s-%s" % (item["source"], item["path"].rsplit("/", 1)[-1])


def url(manifest, item):
    source = manifest["sources"][item["source"]]
    return RAW % (source["repo"], source["commit"], urllib.parse.quote(source["folder"] + item["path"]))


def is_fbx(data):
    """Binary FBX starts with its magic; ASCII FBX has an ``FBXHeaderExtension`` near the start."""
    return data.startswith(b"Kaydara FBX Binary  \x00") or b"FBXHeaderExtension" in data[:4096]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("dest")
    parser.add_argument("--record", action="store_true", help="record sizes and sha256 (first download)")
    args = parser.parse_args(argv)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    get = _physics_fetch().get
    names = [local_name(item) for item in manifest["files"]]
    if len(set(names)) != len(names):
        raise SystemExit("local names collide")
    for item in manifest["files"]:
        target = dest / local_name(item)
        if "sha256" in item and target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == item["sha256"]:
            continue
        data = get(url(manifest, item))
        if not is_fbx(data):
            raise SystemExit("%s is not an FBX (starts %r)" % (item["path"], data[:24]))
        digest = hashlib.sha256(data).hexdigest()
        if args.record:
            item["bytes"], item["sha256"] = len(data), digest
        elif digest != item.get("sha256"):
            raise SystemExit("%s: sha256 mismatch" % item["path"])
        target.write_bytes(data)
    if args.record:
        MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print("%d FBX files in %s" % (len(manifest["files"]), dest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
