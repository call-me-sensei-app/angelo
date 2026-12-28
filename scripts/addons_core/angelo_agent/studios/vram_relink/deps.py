# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-OS dependency audit, relinking, Collect-Project archiving & bundle verification."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import time
import unicodedata

from .._shared.fingerprint import assert_within_root, validate_safe_rel_path
from .._shared.validation import make_error_receipt, make_measured_receipt
from ...v300_path_guard import require_read_path, require_write_path
from . import solver
from .stabilizer import _resolve_id_path


def collect_all_dependencies():
    import bpy

    deps = []
    for img in bpy.data.images:
        if img.name in {"Render Result", "Viewer Node"} or img.packed_file is not None or img.source == "GENERATED":
            continue
        p = _resolve_id_path(img)
        if p is None:
            continue
        tiles = list(getattr(img, "tiles", ()) or ())
        fp_str = str(img.filepath or "")
        udim_tok = "<UDIM>" if "<UDIM>" in fp_str else ("<udim>" if "<udim>" in fp_str else ("<UVTILE>" if "<UVTILE>" in fp_str else ""))
        if img.source == "TILED" and tiles and udim_tok:
            for t in tiles:
                tp = Path(str(p).replace(udim_tok, str(t.number)))
                deps.append({
                    "kind": "IMAGE_UDIM", "id_name": img.name, "id_block": img, "raw": img.filepath,
                    "path": tp, "exists": tp.is_file(), "udim_token": udim_tok, "tile_num": str(t.number),
                })
        else:
            deps.append({"kind": "IMAGE", "id_name": img.name, "id_block": img, "raw": img.filepath, "path": p, "exists": p.is_file()})
    for kind, coll in (
        ("MOVIECLIP", bpy.data.movieclips),
        ("SOUND", bpy.data.sounds),
        ("FONT", bpy.data.fonts),
        ("LIBRARY", bpy.data.libraries),
        ("CACHEFILE", getattr(bpy.data, "cache_files", ())),
        ("VOLUME", getattr(bpy.data, "volumes", ())),
    ):
        for blk in coll:
            if getattr(blk, "packed_file", None) is not None:
                continue
            p = _resolve_id_path(blk)
            if p is None or str(getattr(blk, "filepath", "")) in {"", "<builtin>"}:
                continue
            deps.append({"kind": kind, "id_name": blk.name, "id_block": blk, "raw": blk.filepath, "path": p, "exists": p.is_file()})
    return deps


def handle_dep_ops(op: str, p: dict, *, dry_run: bool, t0: float):
    if op == "AUDIT_DEPS":
        deps = collect_all_dependencies()
        missing = [{"kind": d["kind"], "id": d["id_name"], "path": str(d["path"])} for d in deps if not d["exists"]]
        ok_deps = [{"kind": d["kind"], "id": d["id_name"], "path": str(d["path"])} for d in deps if d["exists"]]
        return make_measured_receipt(
            "vram_relink_ops", op,
            measured={"total": len(deps), "resolved": len(ok_deps), "missing_count": len(missing), "missing": missing[:20]},
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RELINK":
        try:
            roots = [require_read_path(r) for r in (p.get("search_roots") or ())]
        except Exception as exc:
            return make_error_receipt("vram_relink_ops", "PATH_REFUSED", str(exc), field="search_roots")
        if not roots:
            return make_error_receipt("vram_relink_ops", "VALIDATION", "RELINK requires search_roots.", field="search_roots")
        idx = solver.build_relink_index(roots)
        deps = collect_all_dependencies()
        relinked = []
        still_missing = []
        seen_udim_blocks = set()
        for d in deps:
            if d["exists"]:
                continue
            key = unicodedata.normalize("NFC", d["path"].name).casefold()
            cands = idx.get(key) or []
            if not cands:
                still_missing.append({"kind": d["kind"], "id": d["id_name"], "path": str(d["path"])})
                continue
            chosen = cands[0]
            new_path_str = str(chosen)
            if d["kind"] == "IMAGE_UDIM" and d.get("udim_token") and d.get("tile_num"):
                if d["id_name"] in seen_udim_blocks:
                    continue
                seen_udim_blocks.add(d["id_name"])
                new_path_str = str(chosen).replace(d["tile_num"], d["udim_token"])
            relinked.append({"id": d["id_name"], "kind": d["kind"], "new_path": new_path_str, "match": "NAME_NFC"})
            if not dry_run:
                d["id_block"].filepath = new_path_str
                if hasattr(d["id_block"], "reload"):
                    try:
                        d["id_block"].reload()
                    except Exception:
                        pass
        return make_measured_receipt(
            "vram_relink_ops", op,
            measured={"dry_run": dry_run, "relinked_count": len(relinked), "relinked": relinked[:20], "still_missing": still_missing[:20]},
            changed=[r["id"] for r in relinked[:16]] if not dry_run else [],
            scene_changed=not dry_run and bool(relinked),
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "COLLECT_PROJECT":
        bdir_raw = p.get("bundle_dir")
        if not bdir_raw:
            return make_error_receipt("vram_relink_ops", "VALIDATION", "COLLECT_PROJECT requires bundle_dir.", field="bundle_dir")
        try:
            broot = require_write_path(bdir_raw)
        except Exception as exc:
            return make_error_receipt("vram_relink_ops", "PATH_REFUSED", str(exc), field="bundle_dir")
        deps = collect_all_dependencies()
        seen_cf: set[str] = set()
        entries = []
        missing = []
        for d in deps:
            if not d["exists"]:
                missing.append({"kind": d["kind"], "id": d["id_name"], "path": str(d["path"])})
                continue
            cat = d["kind"].lower()
            dest = solver.safe_bundle_target(broot, cat, d["path"], seen_cf)
            rel = str(dest.relative_to(broot)).replace("\\", "/")
            sha = solver.file_sha256(d["path"])
            entries.append({
                "kind": d["kind"], "id": d["id_name"], "rel_path": rel, "sha256": sha,
                "bytes": d["path"].stat().st_size, "_src": str(d["path"]), "_dest": str(dest),
            })

        manifest_p = broot / "angelo_bundle_manifest.json"
        if not dry_run:
            broot.mkdir(parents=True, exist_ok=True)
            for e in entries:
                dst = Path(e["_dest"])
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_suffix(dst.suffix + ".tmp")
                shutil.copy2(e["_src"], tmp)
                os.replace(tmp, dst)
            clean_entries = [{k: v for k, v in e.items() if not k.startswith("_")} for e in entries]
            manifest = {"version": 1, "files": clean_entries, "missing": missing}
            tmp_m = manifest_p.with_suffix(".json.tmp")
            tmp_m.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
            os.replace(tmp_m, manifest_p)

        return make_measured_receipt(
            "vram_relink_ops", op,
            measured={
                "dry_run": dry_run, "bundle_dir": str(broot), "manifest_path": str(manifest_p),
                "bundled_files": len(entries), "missing_count": len(missing),
                "bundle_sha256": solver.file_sha256(manifest_p) if (not dry_run and manifest_p.is_file()) else "",
            },
            artifacts=[str(manifest_p)] if not dry_run else [],
            external_effects=[f"write_dir:{broot}"] if not dry_run else [],
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "VERIFY_BUNDLE":
        mp_raw = p.get("manifest_path") or (str(Path(p["bundle_dir"]) / "angelo_bundle_manifest.json") if p.get("bundle_dir") else None)
        if not mp_raw:
            return make_error_receipt("vram_relink_ops", "VALIDATION", "VERIFY_BUNDLE requires manifest_path or bundle_dir.")
        try:
            mp = require_read_path(mp_raw, forbid_symlinks=True)
        except Exception as exc:
            return make_error_receipt("vram_relink_ops", "PATH_REFUSED", str(exc), field="manifest_path")
        if not mp.is_file():
            return make_error_receipt("vram_relink_ops", "NOT_FOUND", f"Bundle manifest not found: {mp}")
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
        except Exception as exc:
            return make_error_receipt("vram_relink_ops", "VALIDATION", f"Malformed bundle manifest JSON: {exc}", field="manifest_path")
        if not isinstance(data, dict):
            return make_error_receipt("vram_relink_ops", "VALIDATION", "Bundle manifest root must be a JSON object.", field="manifest_path")
        broot = mp.parent
        ok_cnt = 0
        mismatches = []
        for entry in data.get("files") or ():
            rel = str(entry.get("rel_path") or "")
            try:
                safe_rel = validate_safe_rel_path(rel)
                raw_cand = broot / safe_rel
                if raw_cand.is_symlink():
                    mismatches.append({"rel_path": rel, "reason": "SYMLINK_FORBIDDEN"})
                    continue
                target = assert_within_root(broot, raw_cand)
            except ValueError:
                mismatches.append({"rel_path": rel, "reason": "UNSAFE_PATH"})
                continue
            if not target.is_file():
                mismatches.append({"rel_path": rel, "reason": "MISSING"})
            elif solver.file_sha256(target) != entry.get("sha256"):
                mismatches.append({"rel_path": rel, "reason": "SHA256_MISMATCH"})
            else:
                ok_cnt += 1
        return make_measured_receipt(
            "vram_relink_ops", op,
            measured={"manifest_path": str(mp), "verified_files": ok_cnt, "mismatches": mismatches, "valid": len(mismatches) == 0},
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    return None
