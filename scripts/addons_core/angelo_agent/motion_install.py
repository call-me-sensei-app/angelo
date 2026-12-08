# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Installing, checking and removing a motion pack (doc/angelo/ai_motion.rst, "Download").

A pack (``motion_models.PACKS``) downloads only after the person accepted each of its licences on the card; the
acceptance (which licences, when) is recorded with the install. Every file comes from Angelo's mirror, resumable, and
is kept only when its size and SHA-256 are the pinned ones (``update_download.fetch``: a ``.part`` file until it
matches, never opened before). Files are placed as a Hugging Face cache (``motion_models.hf_cache_path``) with each
model's ``refs/main`` written, so the worker loads them offline with upstream code unchanged.

The folder (``root``): ``<Angelo's user folder, beside its version folders>/motion`` (``ANGELO_MOTION_DIR``
overrides), so an app update keeps it and a version's settings copy never carries 18 GB. Angelo registers it at
startup (``register``, from ``script_confinement_blender.register_fixed_folders``) and agent scripts can't write it
(write-only for scripts, as the updates folder): the private runtime runs Python from it.

``Installer`` runs on a worker thread; the card polls its ``state``. No bpy except in ``root``.
"""

import json
import os
import threading
import time
from pathlib import Path

from . import motion_models, owned_paths, product_env, shared_replace, update_download

MANIFEST = "installed.json"


def root():
    """The motion folder, or None when Blender reports no absolute user folder."""
    override, _ = product_env.lookup("MOTION_DIR")
    if override:
        return Path(os.path.normpath(os.path.expanduser(override)))
    try:
        import bpy
        user = bpy.utils.resource_path('USER')
    except Exception:   # noqa: BLE001 - outside Blender: no default folder.
        return None
    if not user or not os.path.isabs(user):
        return None
    return Path(os.path.normpath(os.path.join(os.path.dirname(os.path.normpath(user)), "motion")))


def register():
    """Name the folder for C at startup, before any script region: a fixed folder (``fixed_folders``, the one caller
    of ``owned_paths.register_writable``)."""
    folder = root()
    if folder is None:
        return ""
    from . import fixed_folders
    return str(fixed_folders.register(folder))


def models_dir(base):
    return Path(base) / "models"


def read_manifest(base):
    path = Path(base) / MANIFEST
    try:
        data = json.loads(shared_replace.read_text(path))   # Another Angelo window's install may replace it.
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_manifest(base, data):
    path = Path(base) / MANIFEST
    part = path.with_name(path.name + ".part")
    owned_paths.require_writable(part).write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    shared_replace.replace(part, path, told=False)


def installed(base, pack_id):
    """True when the pack's record is complete and every file is there at its pinned size (a quick check: the full
    digest was checked when each file arrived)."""
    entry = read_manifest(base).get("packs", {}).get(pack_id)
    if not entry or entry.get("complete") is not True:
        return False
    models = models_dir(base)
    for model, file in motion_models.pack_files(pack_id):
        try:
            path = motion_models.hf_cache_path(models, model, file)
            if path.stat().st_size != file.size:
                return False
        except (OSError, ValueError):   # ValueError: a catalogue path it can't place is never installed.
            return False
    return True


class InstallError(Exception):
    def __init__(self, code, detail=""):
        super().__init__("%s: %s" % (code, detail) if detail else code)
        self.code, self.detail = code, detail


class Installer:
    """One pack's download, on a worker thread. ``state``: {"phase": idle|downloading|done|failed|cancelled,
    "done": bytes, "total": bytes, "file": upstream path, "error": code}."""

    def __init__(self, base, pack_id, accepted, fetch=update_download.fetch, clock=time.time):
        self.base, self.pack_id, self.accepted = Path(base), pack_id, dict(accepted)
        self.fetch, self.clock = fetch, clock
        self.cancel = threading.Event()
        self.state = {"phase": "idle", "done": 0, "total": motion_models.pack_size(pack_id), "file": "", "error": ""}
        self.thread = None

    def check(self):
        if not motion_models.installable(self.pack_id):
            raise InstallError("not_mirrored")
        needed = [l.id for l in motion_models.pack_licences(self.pack_id)]
        missing = [i for i in needed if not self.accepted.get(i)]
        if missing:
            raise InstallError("licence_not_accepted", ", ".join(missing))

    def start(self):
        self.check()
        self.thread = threading.Thread(target=self.run, daemon=True, name="angelo-motion-install")
        self.thread.start()
        return self

    def run(self):
        state = self.state
        state["phase"] = "downloading"
        models = models_dir(self.base)
        done_before = 0
        try:
            self.check()
            owned_paths.require_writable(self.base)
            for model, file in motion_models.pack_files(self.pack_id):
                if self.cancel.is_set():
                    raise update_download.DownloadError("cancelled")
                target = motion_models.hf_cache_path(models, model, file)
                state["file"] = file.path

                def progress(have, _total=None, _before=done_before):
                    state["done"] = _before + int(have)
                self.fetch(update_download.Expected(model.url(file), file.sha256, file.size), target,
                           progress=progress, cancel=self.cancel)
                done_before += file.size
                state["done"] = done_before
                if model.kind == "huggingface":
                    ref = motion_models.hf_ref_path(models, model)
                    ref.parent.mkdir(parents=True, exist_ok=True)
                    if not ref.exists() or shared_replace.read_text(ref).strip() != model.revision:
                        ref.write_text(model.revision, encoding="utf-8")
            for licence in motion_models.pack_licences(self.pack_id):   # The notices travel with the files.
                if licence.notice:
                    notice = models / ("NOTICE-%s.txt" % licence.id)
                    notice.write_text("\n".join(filter(None, [licence.notice, licence.attribution, licence.url]))
                                      + "\n", encoding="utf-8")
            data = read_manifest(self.base)
            data.setdefault("packs", {})[self.pack_id] = {
                "complete": True, "installed_at": int(self.clock()),
                "accepted": {k: v for k, v in self.accepted.items() if v},
                "models": {m.id: m.revision for m in (motion_models.MODELS[i]
                                                       for i in motion_models.PACKS[self.pack_id].models)}}
            _write_manifest(self.base, data)
            state["phase"] = "done"
        except update_download.DownloadError as error:
            state["phase"] = "cancelled" if error.code == "cancelled" else "failed"
            state["error"] = error.code
        except (OSError, InstallError) as error:
            state["phase"], state["error"] = "failed", getattr(error, "code", "io")


def remove(base, pack_id):
    """Remove the pack's files that no other installed pack uses, and its record. Returns bytes freed."""
    base = Path(base)
    data = read_manifest(base)
    others = [p for p in data.get("packs", {}) if p != pack_id]
    keep = {(m.id, f.path) for p in others for m, f in motion_models.pack_files(p)}
    models, freed = models_dir(base), 0
    for model, file in motion_models.pack_files(pack_id):
        if (model.id, file.path) in keep:
            continue
        path = motion_models.hf_cache_path(models, model, file)
        try:
            size = path.stat().st_size
            # A file this process recorded, or one in the registered motion folder (a later launch's).
            if owned_paths.unlink(path):
                freed += size
            elif owned_paths.may_write(path):
                os.unlink(path)
                freed += size
        except OSError:
            pass
    data.get("packs", {}).pop(pack_id, None)
    _write_manifest(base, data)
    return freed
