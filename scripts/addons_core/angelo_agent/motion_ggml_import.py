# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fail-closed SHA-256 local import routines for ``kimodo_ggml``, ``kimodo``, and ``motionbricks`` (NO_NUMPY_OK).

Split out from ``motion_ggml.py`` to stay well under Angelo's 500-line module limit; re-exported from ``motion_ggml``.
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import stat
import time
import uuid

from . import motion_install, motion_models, owned_paths, shared_replace


@contextmanager
def _import_lock(base, pack_id):
    from .motion_ggml import GGMLImportError
    lock_path = Path(base) / ("%s.setup.lock" % pack_id)
    owned_paths.require_writable(Path(base)).mkdir(parents=True, exist_ok=True)
    fd = None
    try:
        fd = os.open(str(owned_paths.require_writable(lock_path)), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode("ascii"))
    except FileExistsError:
        raise GGMLImportError("setup_busy", "another setup or import is already running for %s" % pack_id)
    finally:
        if fd is not None:
            os.close(fd)
    try:
        yield
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def _require_accepted(accepted, licences):
    from .motion_ggml import GGMLImportError
    if not isinstance(accepted, dict) or not accepted:
        raise GGMLImportError("licence_not_accepted", ", ".join(l.id for l in licences))
    missing = [l.id for l in licences if not accepted.get(l.id)]
    if missing:
        raise GGMLImportError("licence_not_accepted", ", ".join(missing))
    return {l.id: str(accepted[l.id]) for l in licences}


def _copy_tree_no_symlinks(src_root, dst_root):
    from .motion_ggml import GGMLImportError, _safe_walk_files
    src_resolved = src_root.resolve()
    files, symlinks = _safe_walk_files(src_root, src_resolved)
    if symlinks:
        raise GGMLImportError("unsafe_symlink", ", ".join(symlinks[:4]))
    dst_root.mkdir(parents=True, exist_ok=True)
    for item in files:
        target = dst_root / item.relative_to(src_root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target, follow_symlinks=False)


def import_ggml_bundle(source_dir, base, *, accepted=None, copy_files=True, clock=time.time):
    """Fail-closed SHA-256 verified, lock-guarded, rollback-safe import of a kimodo.cpp GGML bundle."""
    from .motion_ggml import (
        GGML_INSTALL_RECORD, GGMLImportError, ggml_licences, ggml_root, inspect_ggml_bundle, sha256_file,
    )
    lic_map = _require_accepted(accepted, ggml_licences())
    src_raw = Path(source_dir)
    if src_raw.is_symlink() or not src_raw.is_dir():
        raise GGMLImportError("missing_folder", str(src_raw))
    src = src_raw.resolve()
    bundle = inspect_ggml_bundle(src, verify_hashes=True)
    if not bundle.ok:
        raise GGMLImportError("invalid_ggml_bundle", ", ".join(bundle.errors))
    dest = ggml_root(base)
    owned_paths.require_writable(Path(base))
    with _import_lock(base, "kimodo_ggml"):
        if copy_files and src != dest.resolve():
            token = uuid.uuid4().hex[:10]
            staging = Path(base) / ("ggml.staging.%s" % token)
            backup = Path(base) / ("ggml.backup.%s" % token)
            try:
                _copy_tree_no_symlinks(src, staging)
                verified_staging = inspect_ggml_bundle(staging, verify_hashes=True)
                if not verified_staging.ok:
                    raise GGMLImportError("invalid_ggml_bundle", ", ".join(verified_staging.errors))
                if dest.exists():
                    owned_paths.require_writable(dest).rename(backup)
                try:
                    staging.rename(dest)
                except Exception:
                    if backup.exists() and not dest.exists():
                        backup.rename(dest)
                    raise
                if backup.exists():
                    shutil.rmtree(owned_paths.require_writable(backup), ignore_errors=True)
            except Exception:
                if staging.exists():
                    shutil.rmtree(staging, ignore_errors=True)
                raise
        else:
            dest = src

        installed_bundle = inspect_ggml_bundle(dest, verify_hashes=True)
        if not installed_bundle.ok or not installed_bundle.binary:
            raise GGMLImportError("invalid_ggml_bundle", ", ".join(installed_bundle.errors))
        bin_path = Path(installed_bundle.binary)
        try:
            mode = bin_path.stat().st_mode
            if not (mode & stat.S_IXUSR):
                os.chmod(bin_path, mode | stat.S_IXUSR)
        except OSError:
            pass
        if not owned_paths.vouch_program(bin_path):
            raise GGMLImportError("not_runnable", "the kimodo.cpp binary could not be vouched")

        record = {
            "engine": "kimodo_ggml",
            "installed_at": int(clock()),
            "source_name": src.name,
            "accepted": lic_map,
            "binary": bin_path.name,
            "binary_sha256": sha256_file(bin_path),
            "text_encoder": Path(installed_bundle.text_encoder).name,
            "motion_model": Path(installed_bundle.motion_model).name,
            "supports_constraints": installed_bundle.supports_constraints,
            "supports_multi_prompt": installed_bundle.supports_multi_prompt,
            "total_bytes": installed_bundle.total_bytes,
        }
        rec_path = Path(base) / GGML_INSTALL_RECORD
        part = rec_path.with_name(rec_path.name + ".part." + uuid.uuid4().hex[:8])
        owned_paths.require_writable(part).write_text(json.dumps(record, indent=1, sort_keys=True), encoding="utf-8")
        shared_replace.replace(part, rec_path, told=False)
        return {"ok": True, "pack": "kimodo_ggml", "root": str(dest), "bundle": record}


def _find_local_pack_file(source, source_resolved, model, file_entry):
    from .motion_ggml import _within_root
    candidates = (
        motion_models.hf_cache_path(source, model, file_entry),
        motion_models.hf_cache_path(source / "models", model, file_entry),
        source / model.id / model.revision[:12] / file_entry.path,
        source / model.id / file_entry.path,
        source / file_entry.path,
        source / Path(file_entry.path).name,
    )
    for cand in candidates:
        if cand.is_file() and _within_root(cand, source_resolved):
            return cand
    return None


def import_local_pack(source_dir, base, pack_id, *, accepted=None, clock=time.time):
    """SHA-256-verified import of a pre-downloaded ``kimodo``, ``motionbricks``, or ``kimodo_ggml`` pack."""
    from .motion_ggml import GGMLImportError, sha256_file
    if pack_id == "kimodo_ggml":
        return import_ggml_bundle(source_dir, base, accepted=accepted, clock=clock)
    if pack_id not in motion_models.PACKS:
        raise GGMLImportError("unknown_pack", str(pack_id))
    src_raw = Path(source_dir)
    if src_raw.is_symlink() or not src_raw.is_dir():
        raise GGMLImportError("missing_folder", str(src_raw))
    src = src_raw.resolve()
    lic_map = _require_accepted(accepted, motion_models.pack_licences(pack_id))
    pairs = motion_models.pack_files(pack_id)
    verified_sources = []
    for model, file_entry in pairs:
        if file_entry.size is None or not file_entry.sha256:
            raise GGMLImportError("not_pinned", file_entry.path)
        found = _find_local_pack_file(src, src, model, file_entry)
        if found is None:
            raise GGMLImportError("missing_file", "%s/%s" % (model.id, file_entry.path))
        if found.stat().st_size != file_entry.size:
            raise GGMLImportError("size_mismatch", "%s/%s" % (model.id, file_entry.path))
        if sha256_file(found) != file_entry.sha256:
            raise GGMLImportError("digest_mismatch", "%s/%s" % (model.id, file_entry.path))
        verified_sources.append((model, file_entry, found))

    models_dir = motion_install.models_dir(base)
    owned_paths.require_writable(Path(base))
    copied = 0
    with _import_lock(base, pack_id):
        for model, file_entry, found in verified_sources:
            target = motion_models.hf_cache_path(models_dir, model, file_entry)
            target.parent.mkdir(parents=True, exist_ok=True)
            if found.resolve() != target.resolve():
                part = target.with_name(target.name + ".part." + uuid.uuid4().hex[:8])
                try:
                    shutil.copy2(found, owned_paths.require_writable(part), follow_symlinks=False)
                    if part.stat().st_size != file_entry.size or sha256_file(part) != file_entry.sha256:
                        raise GGMLImportError("digest_mismatch", "%s/%s" % (model.id, file_entry.path))
                    shared_replace.replace(part, target, told=False)
                    copied += 1
                finally:
                    part.unlink(missing_ok=True)
            if model.kind == "huggingface":
                ref = motion_models.hf_ref_path(models_dir, model)
                ref.parent.mkdir(parents=True, exist_ok=True)
                ref_part = ref.with_name(ref.name + ".part." + uuid.uuid4().hex[:8])
                owned_paths.require_writable(ref_part).write_text(model.revision, encoding="utf-8")
                shared_replace.replace(ref_part, ref, told=False)

        for licence in motion_models.pack_licences(pack_id):
            if licence.notice:
                notice = models_dir / ("NOTICE-%s.txt" % licence.id)
                n_part = notice.with_name(notice.name + ".part." + uuid.uuid4().hex[:8])
                owned_paths.require_writable(n_part).write_text(
                    "\n".join(filter(None, [licence.notice, licence.attribution, licence.url])) + "\n",
                    encoding="utf-8",
                )
                shared_replace.replace(n_part, notice, told=False)
        manifest = motion_install.read_manifest(base)
        manifest.setdefault("packs", {})[pack_id] = {
            "complete": True,
            "installed_at": int(clock()),
            "accepted": lic_map,
            "models": {m.id: m.revision for m in (motion_models.MODELS[i] for i in motion_models.PACKS[pack_id].models)},
            "imported_local": True,
        }
        motion_install._write_manifest(base, manifest)
    return {"ok": True, "pack": pack_id, "verified_files": len(verified_sources), "copied_files": copied}
