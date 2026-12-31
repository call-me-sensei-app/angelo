# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform Unified Simulation Cache Store (inspect, verify staleness, clear, relocate, bake queue)."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from ...v300_path_guard import safe_filename
from .spec import CACHE_DOMAINS, compute_params_hash

MANIFEST_NAME = "angelo_cache_manifest.json"
CACHE_EXTS = frozenset({".vdb", ".abc", ".usdc", ".usd", ".bphys", ".blob", ".npz", ".bin", ".json", ".ply"})


def _sanitize_sim_name(sim_name):
    raw = str(sim_name or "").strip()
    if not raw:
        return ""
    if raw in {".", ".."} or "/" in raw or "\\" in raw or os.path.isabs(raw) or ".." in Path(raw).parts:
        raise ValueError(f"Unsafe simulation cache name: {sim_name!r}")
    cleaned = safe_filename(raw, fallback="")
    if not cleaned:
        raise ValueError(f"Unsafe simulation cache name: {sim_name!r}")
    return cleaned


def _is_strictly_within(child, parent):
    try:
        c = Path(child).resolve()
        p = Path(parent).resolve()
        c.relative_to(p)
        return c != p
    except ValueError:
        return False


def format_bytes(num_bytes):
    """Human-readable byte formatter across macOS/Windows/Linux."""
    val = float(max(0, int(num_bytes)))
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{int(val)} {unit}" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} GB"


class SimCacheStore:
    """Unified disk cache manager spanning Cloth, Smoke/Fire, Liquid, MPM, Hair, and Fracture."""

    def __init__(self, root_dir):
        self.root = Path(root_dir).expanduser().resolve()

    def domain_dir(self, domain, sim_name=""):
        dom = str(domain or "SMOKE").upper()
        if dom not in CACHE_DOMAINS or dom == "ALL":
            raise ValueError(f"Unsupported simulation cache domain: {domain!r}")
        base = (self.root / dom.lower()).resolve()
        if not _is_strictly_within(base, self.root):
            raise ValueError(f"Cache domain escapes root: {domain!r}")
        if not sim_name:
            return base
        safe = _sanitize_sim_name(sim_name)
        target = (base / safe).resolve()
        if not _is_strictly_within(target, base):
            raise ValueError(f"Simulation cache path escapes domain root: {sim_name!r}")
        return target

    def write_manifest(self, domain, sim_name, *, params, frame_files=(), frame_start=1, fps=24.0, backend="CPU",
                       extra=None, params_hash=None, sample_count=None):
        """Record a cache manifest with parameter hash, relative frame paths, sample count, and disk size."""
        folder = self.domain_dir(domain, sim_name)
        folder.mkdir(parents=True, exist_ok=True)
        folder_res = folder.resolve()
        total_bytes = 0
        files_rel = []
        for f in frame_files:
            fp = Path(f)
            if fp.is_file():
                total_bytes += int(fp.stat().st_size)
                try:
                    rel = fp.resolve().relative_to(folder_res).as_posix()
                except ValueError:
                    rel = fp.name
                files_rel.append(rel)
        s_cnt = int(sample_count) if sample_count is not None else (
            int(extra.get("sample_count")) if isinstance(extra, dict) and extra.get("sample_count") is not None else len(files_rel)
        )
        manifest = {
            "version": 1,
            "domain": str(domain).upper(),
            "sim_name": str(sim_name),
            "params_hash": str(params_hash) if params_hash else compute_params_hash(domain, params),
            "frame_start": int(frame_start),
            "frame_count": max(0, s_cnt),
            "sample_count": max(0, s_cnt),
            "file_count": len(files_rel),
            "fps": float(fps),
            "backend": str(backend),
            "total_bytes": int(total_bytes),
            "files": files_rel,
            "updated_unix": round(time.time(), 2),
        }
        if isinstance(extra, dict):
            manifest["extra"] = dict(extra)
        mpath = folder / MANIFEST_NAME
        tmp = folder / f".{MANIFEST_NAME}.tmp.{os.getpid()}"
        tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(str(tmp), str(mpath))
        return manifest

    def inspect(self, domain="ALL", expected_hashes=None):
        """Inspect all cached simulations under ``self.root``, computing disk size & staleness."""
        dom_filter = str(domain or "ALL").upper()
        expected = dict(expected_hashes or {})
        entries = []
        total_bytes = 0
        total_files = 0
        if not self.root.is_dir():
            return {
                "root": str(self.root),
                "entries": [],
                "total_bytes": 0,
                "total_human": format_bytes(0),
                "total_files": 0,
                "stale_count": 0,
            }

        scan_domains = [d for d in CACHE_DOMAINS if d != "ALL" and (dom_filter == "ALL" or d == dom_filter)]
        for dom in scan_domains:
            ddir = self.root / dom.lower()
            if not ddir.is_dir():
                continue
            for sub in sorted(ddir.iterdir()):
                if not sub.is_dir():
                    continue
                mpath = sub / MANIFEST_NAME
                manifest = {}
                manifest_error = ""
                if not mpath.is_file():
                    manifest_error = "MISSING_MANIFEST"
                else:
                    try:
                        parsed = json.loads(mpath.read_text(encoding="utf-8"))
                        if isinstance(parsed, dict) and parsed.get("params_hash"):
                            manifest = parsed
                        else:
                            manifest_error = "INVALID_MANIFEST"
                    except Exception:
                        manifest_error = "CORRUPT_MANIFEST"
                disk_bytes = 0
                file_count = 0
                for p in sub.rglob("*"):
                    if p.is_file() and p.name != MANIFEST_NAME and p.suffix.lower() in CACHE_EXTS:
                        disk_bytes += int(p.stat().st_size)
                        file_count += 1
                stored_hash = str(manifest.get("params_hash") or "")
                exp_hash = expected.get((dom, sub.name)) or expected.get(sub.name)
                missing_files = [
                    fn for fn in (manifest.get("files") or ())
                    if not (sub / fn).is_file()
                ]
                is_stale = bool(manifest_error) or bool(missing_files) or (bool(exp_hash) and stored_hash != exp_hash)
                total_bytes += disk_bytes
                total_files += file_count
                sample_cnt = int(manifest.get("sample_count") or manifest.get("frame_count") or file_count)
                entries.append({
                    "domain": dom,
                    "sim_name": sub.name,
                    "path": str(sub),
                    "bytes": disk_bytes,
                    "human_size": format_bytes(disk_bytes),
                    "frame_count": sample_cnt,
                    "sample_count": sample_cnt,
                    "file_count": file_count,
                    "params_hash": stored_hash,
                    "manifest_valid": not bool(manifest_error),
                    "manifest_error": manifest_error,
                    "stale": is_stale,
                    "missing_files": len(missing_files),
                    "backend": str(manifest.get("backend") or ""),
                })

        return {
            "root": str(self.root),
            "entries": entries,
            "total_bytes": total_bytes,
            "total_human": format_bytes(total_bytes),
            "total_files": total_files,
            "stale_count": sum(1 for e in entries if e["stale"]),
        }

    def clear(self, domain="ALL", sim_name=""):
        """Delete managed cached simulation folders (requiring a manifest) strictly inside ``self.root``."""
        dom = str(domain or "ALL").upper()
        if sim_name:
            _sanitize_sim_name(sim_name)
        removed_bytes = 0
        removed_dirs = []
        skipped_unmanaged = []
        if not self.root.is_dir():
            return {"removed_dirs": [], "freed_bytes": 0, "freed_human": format_bytes(0)}

        candidates = []
        if dom == "ALL":
            if sim_name:
                safe = _sanitize_sim_name(sim_name)
                for d in CACHE_DOMAINS:
                    if d != "ALL":
                        t = self.domain_dir(d, safe)
                        if t.is_dir():
                            candidates.append(t)
            else:
                for d in CACHE_DOMAINS:
                    if d != "ALL":
                        dd = self.root / d.lower()
                        if dd.is_dir():
                            for sub in sorted(dd.iterdir()):
                                if sub.is_dir():
                                    candidates.append(sub)
        else:
            if sim_name:
                t = self.domain_dir(dom, sim_name)
                if t.is_dir():
                    candidates.append(t)
            else:
                dd = self.domain_dir(dom)
                if dd.is_dir():
                    for sub in sorted(dd.iterdir()):
                        if sub.is_dir():
                            candidates.append(sub)

        for t in candidates:
            rt = t.resolve()
            if not _is_strictly_within(rt, self.root):
                raise ValueError(f"Refusing to delete path outside cache root: {rt}")
            mpath = rt / MANIFEST_NAME
            if not mpath.is_file():
                skipped_unmanaged.append(str(rt))
                continue
            # Delete ONLY manifest-tracked cache files + manifest itself (never wipe foreign user files!).
            tracked_files = []
            try:
                mdata = json.loads(mpath.read_text(encoding="utf-8"))
                if isinstance(mdata, dict):
                    tracked_files = list(mdata.get("files") or ())
            except Exception:
                tracked_files = []
            for rel in tracked_files:
                fp = (rt / rel).resolve()
                if _is_strictly_within(fp, rt) and fp.is_file() and not fp.is_symlink():
                    removed_bytes += int(fp.stat().st_size)
                    fp.unlink()
            removed_bytes += int(mpath.stat().st_size)
            mpath.unlink()
            # Prune empty subdirs inside rt, then rt itself only if completely empty.
            for sub_p in sorted(rt.rglob("*"), reverse=True):
                if sub_p.is_dir() and not any(sub_p.iterdir()):
                    sub_p.rmdir()
            if rt.is_dir() and not any(rt.iterdir()):
                rt.rmdir()
                removed_dirs.append(str(rt))
            else:
                removed_dirs.append(str(rt))

        # Remove now-empty domain folders cleanly
        for d in CACHE_DOMAINS:
            if d != "ALL":
                dd = self.root / d.lower()
                if dd.is_dir() and not any(dd.iterdir()):
                    dd.rmdir()

        return {
            "removed_dirs": removed_dirs,
            "skipped_unmanaged": skipped_unmanaged,
            "freed_bytes": removed_bytes,
            "freed_human": format_bytes(removed_bytes),
        }

    def relocate(self, new_root_dir, domain="ALL"):
        """Safely copy, verify, and swap cached simulation data to ``new_root_dir``."""
        dst_root = Path(new_root_dir).expanduser().resolve()
        src_root = self.root.resolve()
        if dst_root == src_root:
            raise ValueError("Destination cache root is identical to the current cache root.")
        if _is_strictly_within(dst_root, src_root) or _is_strictly_within(src_root, dst_root):
            raise ValueError("Destination cache root cannot be nested inside or wrap the current cache root.")

        dom = str(domain or "ALL").upper()
        scan_domains = [d for d in CACHE_DOMAINS if d != "ALL" and (dom == "ALL" or d == dom)]
        # Pre-flight: refuse overwriting any non-empty foreign folder at destination
        pending = []
        for d in scan_domains:
            src = src_root / d.lower()
            if not src.is_dir():
                continue
            dst = dst_root / d.lower()
            if dst.exists() and any(dst.iterdir()):
                raise ValueError(f"Refusing to overwrite non-empty destination directory: {dst}")
            pending.append((d, src, dst))

        dst_root.mkdir(parents=True, exist_ok=True)
        moved = []
        path_map = {}
        for d, src, dst in pending:
            src_files = sorted(p.relative_to(src) for p in src.rglob("*") if p.is_file())
            shutil.copytree(src, dst, dirs_exist_ok=True)
            # Verify every copied file exists and matches byte size before removing source
            for rel in src_files:
                s_fp = src / rel
                d_fp = dst / rel
                if not d_fp.is_file() or d_fp.stat().st_size != s_fp.stat().st_size:
                    shutil.rmtree(dst, ignore_errors=True)
                    raise IOError(f"Cache relocate verification failed for {rel}")
            shutil.rmtree(src)
            moved.append(d)
            path_map[str(src)] = str(dst)

        self.root = dst_root
        return {"new_root": str(dst_root), "old_root": str(src_root), "moved_domains": moved, "path_map": path_map}
