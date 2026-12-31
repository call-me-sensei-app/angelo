# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Preserve native PointCache memory frames across destructive Blender disk toggles."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid

from ... import owned_paths, private_roots

_MANIFEST_NAME = "_angelo_manifest.json"
# Blender writes %06d, optionally followed by _%02u. Cache names may end in digits.
_FRAME = re.compile(r".*?_(-?[0-9]{5,})(?:_[0-9]{2,3})?\.bphys$")


def mem_backup_root():
    root = private_roots.scratch_root() / "angelo-ptcache-mem"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("Unsafe PointCache backup root")
    return root


def _new_dir(prefix):
    path = Path(tempfile.mkdtemp(prefix=prefix, dir=mem_backup_root()))
    owned_paths.own(path)
    return path


def _discard(path):
    if path is not None:
        shutil.rmtree(path, ignore_errors=True)
        owned_paths.disown(path)


def noop_ptcache_dir():
    return str(Path(tempfile.gettempdir()) / f"angelo-ptcache-noop-{uuid.uuid4().hex}")


def _frame(name):
    match = _FRAME.fullmatch(name)
    if not match or any(c in name for c in "/\\:\0") or Path(name).is_absolute():
        raise ValueError(f"Invalid PointCache frame filename {name!r}")
    frame = int(match[1])
    if match[1] != f"{frame:06d}" or abs(frame) > 1048574:
        raise ValueError(f"Invalid PointCache frame number in {name!r}")
    return frame


def count_frame_bphys(names):
    return sum(_frame(n) != 0 for n in names)


def mem_cache_frame_count(pc):
    """Blender formats the count as a grouped integer before the byte measurement."""
    match = re.search(r"\d+(?:[,\.\s\u202f]\d{3})*", str(getattr(pc, "info", "")))
    return int(re.sub(r"\D", "", match[0])) if match else 0


def has_mem_cache_frames(pc):
    return bool(getattr(pc, "is_baked", False)) or mem_cache_frame_count(pc) > 0


def _saved():
    try:
        import bpy
    except ImportError:
        return False
    return bool(bpy.data.filepath)


def set_baked(pc, baked):
    if bool(getattr(pc, "is_baked", False)) != baked:
        import bpy
        with bpy.context.temp_override(point_cache=pc):
            op = bpy.ops.ptcache.bake_from_cache if baked else bpy.ops.ptcache.free_bake
            if "FINISHED" not in op() or pc.is_baked != baked:
                raise RuntimeError("Blender refused to restore the PointCache bake flag")


def _set(pc, **values):
    for field, value in values.items():
        if getattr(pc, field, None) != value:
            setattr(pc, field, value)
            if getattr(pc, field) != value:
                raise RuntimeError(f"Blender refused PointCache {field}={value!r}")


def cache_state(pc):
    return {k: getattr(pc, k) for k in (
        "use_external", "filepath", "name", "index", "frame_start", "frame_end",
        "use_disk_cache", "is_baked", "use_library_path",
    ) if hasattr(pc, k)}


def _external(pc, path, name, index):
    # Never let intermediate combinations of prefix, index and path load a sibling cache.
    _set(pc, filepath=noop_ptcache_dir(), use_external=True, name=name, index=index)
    _set(pc, filepath=path)


def restore_settings(pc, state, *, reload=False):
    """Change the disk flag only in isolation. Internal name changes can rename real files."""
    ext, disk = state["use_external"], state["use_disk_cache"]
    name, index = state["name"], state["index"]
    if reload or any(getattr(pc, k, None) != state[k] for k in (
        "use_external", "use_disk_cache", "name", "index", "filepath",
    )):
        _external(pc, noop_ptcache_dir(), name, index)
        if "use_library_path" in state:
            _set(pc, use_library_path=state["use_library_path"])
        if ext:
            if not disk and pc.use_disk_cache:
                _set(pc, use_disk_cache=False)
                _set(pc, index=index)
            _set(pc, filepath=state["filepath"])
        else:
            if pc.use_disk_cache != disk:
                _set(pc, use_disk_cache=disk)
            _set(pc, index=index, name=name, use_external=False, filepath=state["filepath"])
    _set(pc, frame_start=state["frame_start"], frame_end=state["frame_end"])
    if "is_baked" in state and hasattr(pc, "is_baked"):
        set_baked(pc, state["is_baked"])
    for key, value in state.items():
        if getattr(pc, key, None) != value:
            raise RuntimeError(f"PointCache read-back failed for {key}")


def _finish_memory(pc, original, expected):
    # Setting filepath to a nonexistent directory leaves the disk bit clear.
    # The info getter counts points while external and frames only once internal.
    _set(pc, filepath=noop_ptcache_dir(), name=original["name"], index=original["index"], use_external=False)
    _set(pc, filepath=original["filepath"],
         frame_start=original["frame_start"], frame_end=original["frame_end"])
    if "is_baked" in original:
        set_baked(pc, original["is_baked"])
    actual = mem_cache_frame_count(pc)
    if pc.use_disk_cache or actual != expected:
        raise RuntimeError(f"PointCache memory re-import recovered {actual}/{expected} frames")


def _link_or_copy(src, dst):
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def _data_files(directory):
    return sorted(name for name in os.listdir(directory) if name.endswith(".bphys"))


def snapshot_mem_cache(pc):
    """Export into an empty directory. Keep a second directory until RNA read-back succeeds."""
    if not has_mem_cache_frames(pc) or not _saved():
        return None
    if getattr(pc, "is_baking", False):
        raise ValueError("Cannot export a running bake")
    if pc.use_external or pc.use_disk_cache:
        raise ValueError("Expected an internal memory PointCache")
    original = cache_state(pc)
    expected = mem_cache_frame_count(pc)
    work = _new_dir("snap_")
    keep = None
    preserve = False
    try:
        with owned_paths.angelo_writes(work):
            try:
                _set(pc, filepath=str(work), use_external=True, use_disk_cache=True)
            except Exception:
                # On export refusal C++ leaves the memory cache intact. Never toggle it off.
                if not pc.use_disk_cache:
                    _set(pc, filepath=noop_ptcache_dir(), name=original["name"], index=original["index"], use_external=False)
                    _set(pc, filepath=original["filepath"])
                else:
                    preserve = True
                raise

            names = []
            copied = False
            try:
                names = _data_files(work)
                keep = _new_dir("keep_")
                for name in names:
                    _link_or_copy(work / name, keep / name)
                copied = True
                files = {name: (work / name).read_bytes() for name in names}
                exported = count_frame_bphys(names)
                if not exported or exported != expected or not all(files.values()):
                    raise RuntimeError(f"Incomplete PointCache export ({exported}/{expected} frames)")
                return files, pc.name, pc.index
            finally:
                try:
                    # If copying itself failed (including ENOSPC), the baked flag prevents
                    # BKE_ptcache_id_clear from unlinking the only surviving native export.
                    if not copied and not pc.is_baked:
                        set_baked(pc, True)
                    frames = [_frame(n) for n in names if _frame(n)]
                    if frames:
                        _set(pc, frame_start=min(original["frame_start"], min(frames)),
                             frame_end=max(original["frame_end"], max(frames)))
                    _set(pc, use_disk_cache=False)
                    _finish_memory(pc, original, max(expected, len(frames)))
                except Exception as exc:
                    preserve = True
                    # Preserve the original export location even for unbaked caches.
                    if copied:
                        try:
                            for name in names:
                                if not (work / name).exists():
                                    _link_or_copy(keep / name, work / name)
                        except OSError:
                            raise RuntimeError(f"{exc}. Recovery frames preserved at {keep}") from exc
                    _discard(keep)
                    raise RuntimeError(f"{exc}. Recovery frames preserved at {work}") from exc
    finally:
        if not preserve:
            _discard(work)
            _discard(keep)


def save_mem_backup_dir(mem_files, *, generation=None):
    """Keep a checksum inventory independent of any later directory enumeration."""
    names = sorted(mem_files)
    count = count_frame_bphys(names)
    if not count or not all(mem_files.values()):
        raise ValueError("PointCache memory backup is empty")
    dst = _new_dir("prev_")
    try:
        checksums = {}
        for name, data in mem_files.items():
            if (dst / name).write_bytes(data) != len(data):
                raise OSError(f"Incomplete PointCache backup write for {name}")
            checksums[name] = hashlib.sha256(data).hexdigest()
        manifest = {"files": names, "expected_frames": count, "sha256": checksums}
        if generation is not None:
            manifest["generation"] = generation
        (dst / _MANIFEST_NAME).write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
        return str(dst)
    except Exception:
        _discard(dst)
        raise


def _manifest_path(src):
    if (not stat.S_ISDIR(src.lstat().st_mode) or src.resolve().parent != mem_backup_root().resolve()
            or not src.name.startswith("prev_")):
        raise ValueError("Unrecognized PointCache backup directory")
    manifest = src / _MANIFEST_NAME
    if not stat.S_ISREG(manifest.lstat().st_mode):
        raise ValueError("Invalid PointCache manifest file")
    return manifest


def discard_generation_backup(entry):
    """Release the attachment's private copy only after successful pipeline rollback."""
    if not entry.get("mem_backup_dir") or not entry.get("directory_identity"):
        return
    src = Path(entry["mem_backup_dir"])
    manifest = _manifest_path(src)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data.get("generation") != [entry["attached_filepath"], entry["directory_identity"]]:
        raise ValueError("PointCache backup does not match the discarded generation")
    # Delete only the listed files. Never recursively delete a path from a scene property.
    names = data["files"]
    if sorted(names) != _data_files(src) or sorted(names) != sorted(entry["mem_manifest"]):
        raise ValueError("PointCache backup inventory changed before cleanup")
    count_frame_bphys(names)
    for name in names:
        (src / name).unlink()
    manifest.unlink()
    src.rmdir()
    owned_paths.disown(src)


def _validated_files(mem_source, expected_files, expected_frames):
    src = Path(mem_source)
    manifest = _manifest_path(src)
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        names = data["files"]
        count = data["expected_frames"]
        hashes = data["sha256"]
        if (not isinstance(names, list) or sorted(set(names)) != names or type(count) is not int or count < 1
                or count_frame_bphys(names) != count or sorted(hashes) != names
                or (expected_files is not None and sorted(expected_files) != names)
                or (expected_frames is not None and expected_frames != count)
                or _data_files(src) != names):
            raise ValueError("Frame inventory mismatch")
    except (KeyError, TypeError, ValueError) as exc:
        raise FileNotFoundError(f"Incomplete PointCache backup at {src}: {exc}") from exc
    for name in names:
        path = src / name
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f"Invalid PointCache frame {name}")
        payload = path.read_bytes()
        if not payload or hashlib.sha256(payload).hexdigest() != hashes[name]:
            raise FileNotFoundError(f"Corrupt PointCache backup frame {name}")
        yield name, payload


def validate_mem_backup_dir(mem_source, *, expected_files=None, expected_frames=None):
    files = [Path(mem_source) / name for name, _ in _validated_files(mem_source, expected_files, expected_frames)]
    return files, count_frame_bphys(f.name for f in files)


@contextmanager
def stage_memory(source, *, expected_files=None, expected_frames=None, identity=None):
    """Copy and check every frame before touching active_index. Never give Blender the backup itself."""
    work = _new_dir("rb_")
    try:
        disk_source = isinstance(source, (str, Path))
        items = _validated_files(source, expected_files, expected_frames) if disk_source else source.items()
        frames = []
        for name, data in items:
            frame = _frame(name)
            if identity:
                prefix, index = identity
                suffix = f"_{index:02d}" if index >= 0 else ""
                if name != f"{prefix}_{frame:06d}{suffix}.bphys":
                    raise ValueError("Memory backup does not belong to the recorded cache name and index")
            if frame:
                frames.append(frame)
            if len(os.fsencode(work / name)) >= 1024:
                raise ValueError("PointCache staging path exceeds Blender's file path limit")
            if not data or (work / name).write_bytes(data) != len(data):
                raise OSError(f"Incomplete PointCache staging write for {name}")
        if not frames or len(frames) != len(set(frames)) or (expected_frames and expected_frames != len(frames)):
            raise ValueError("Incomplete or ambiguous PointCache backup")
        yield work, frames
    finally:
        _discard(work)


def import_staged_memory(pc, staged, mem_name, mem_index, original):
    work, frames = staged
    with owned_paths.angelo_writes(work):
        _external(pc, str(work), mem_name, mem_index)
        if not pc.use_disk_cache:
            raise RuntimeError("Blender did not load the staged PointCache")
        _set(pc, frame_start=min(frames), frame_end=max(1, max(frames)), use_disk_cache=False)
    _finish_memory(pc, original, len(frames))


def restore_mem_cache(pc, mem_source, mem_nm, mem_idx, *, orig_name, orig_index, frame_start, frame_end,
                      noop_dir=None, expected_files=None, expected_frames=None, orig_filepath="", baked=None):
    before = cache_state(pc)
    original = dict(name=orig_name, index=orig_index, filepath=orig_filepath,
                    frame_start=frame_start, frame_end=frame_end)
    if baked is not None:
        original["is_baked"] = baked
    with stage_memory(mem_source, expected_files=expected_files, expected_frames=expected_frames,
                      identity=(mem_nm, mem_idx)) as staged:
        try:
            import_staged_memory(pc, staged, mem_nm, mem_idx, original)
        except Exception as exc:
            try:
                restore_settings(pc, before, reload=True)
            except Exception as err:
                raise RuntimeError(f"{exc} (attachment rollback failed: {err})") from exc
            raise
