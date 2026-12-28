# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-Blender CLI converter between stock ``.blend`` and compact ``.angelo`` (single or multi-scene bundle).

Runs directly with Angelo's bundled Python (``python3 -I scripts/angelo/angelo_convert.py ...``) or
through ``angelo convert`` / ``angelo lite convert`` with zero Blender startup and zero GPU required.
Identical across macOS, Windows, and Linux.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from . import analyzer, angelo_codec

_OWNER_LABELS = {
    "IM": "Textures (IM)",
    "ME": "Meshes (ME)",
    "KE": "Shape Keys (KE)",
    "AC": "Animation (AC)",
    "OB": "Objects (OB)",
    "MA": "Materials (MA)",
    "NT": "Node Trees (NT)",
    "AR": "Armatures (AR)",
    "GP": "Grease Pencil (GP)",
    "PT": "Point Clouds (PT)",
    "CV": "Curves/Hair (CV)",
    "VO": "Volumes (VO)",
}


def _is_angelo_dir(path: Path) -> bool:
    return path.is_dir() and (path / analyzer.ANGELO_BUNDLE_MANIFEST).is_file()


def _bundled_python_hint() -> str:
    if sys.platform == "darwin":
        return "Angelo.app/Contents/Resources/<ver>/python/bin/python3 -I scripts/angelo/angelo_convert.py"
    if sys.platform == "win32":
        return "<Angelo>\\<ver>\\python\\bin\\python.exe -I scripts\\angelo\\angelo_convert.py"
    return "<Angelo>/<ver>/python/bin/python3 -I scripts/angelo/angelo_convert.py"


def convert_path(
    src: str | os.PathLike[str],
    dst: str | os.PathLike[str] | None = None,
    *,
    bundle_mode: str = "AUTO",
    unpack_mode: str = "BLEND",
    restore_zstd: str = "STOCK_SEEKABLE",
    zstd_level: int = 19,
    seek_frame_mb: int = angelo_codec.DEFAULT_SEEK_FRAME_MB,
    blend_zstd: str = "MAX",
    main_member: str = "",
    verify: bool = True,
    overwrite: bool = False,
) -> dict:
    """Auto-convert between ``.blend`` (file or folder) and ``.angelo`` (single file, bundle, or workspace folder).

    Conversion matrix:
      - ``file.blend`` -> ``file.angelo`` (single ``ANGELO01``) [or ``out.blend`` -> re-compressed stock ``.blend``]
      - ``folder/`` (multiple ``.blend`` / ``.angelo`` files) -> ``folder.angelo`` (``ANGBDL01`` bundle)
        or ``folder_workspace.angelo/`` concurrent workspace directory when ``bundle_mode="DIRECTORY"``
      - ``file.angelo`` (single ``ANGELO01``) -> ``file.blend`` (bit-exact stock ``.blend``, SHA-256 verified)
      - ``bundle.angelo`` (``ANGBDL01`` bundle or concurrent ``.angelo`` dir) -> ``bundle_blends/`` **folder** of
        restored stock ``.blend`` files (or concurrent ``.angelo`` dir when ``unpack_mode="ANGELO_DIR"``)

    Refuses overwriting existing files or non-empty folders unless ``overwrite=True``.
    """
    src_p = Path(src)
    if src_p.is_symlink():
        raise ValueError(f"Refusing symlink input: {src_p}")
    if not src_p.exists():
        raise FileNotFoundError(f"Input path does not exist: {src_p}")

    bmode = str(bundle_mode or "AUTO").upper()
    umode = str(unpack_mode or "BLEND").upper()
    rmode = str(restore_zstd or "STOCK_SEEKABLE").upper()
    eff_seek_mb = max(1, min(angelo_codec.MAX_SEEK_FRAME_MB, int(seek_frame_mb)))

    # Case 1: Input is a .angelo multi-scene bundle (ANGBDL01)
    if analyzer.is_angelo_bundle_file_fast(src_p):
        if dst is not None and Path(dst).suffix.lower() == ".blend":
            raise ValueError(
                f"Input '{src_p.name}' is a multi-scene .angelo bundle and unpacks to a folder, not a single .blend file."
            )
        default_dir = src_p.with_name(
            src_p.stem + ("_workspace.angelo" if umode == "ANGELO_DIR" else "_blends")
        )
        out_dir = Path(dst) if dst is not None else default_dir
        return angelo_codec.decode_angelo_bundle(
            src_p,
            out_dir,
            unpack_mode=umode,
            restore_zstd=rmode,
            verify_sha256=verify,
            overwrite=overwrite,
        )

    # Case 2: Input is a concurrent .angelo workspace directory (contains angelo_bundle.json)
    if _is_angelo_dir(src_p):
        if bmode == "BUNDLE" or (
            dst is not None and Path(dst).suffix.lower() == ".angelo" and umode != "ANGELO_DIR"
        ):
            out_file = Path(dst) if dst is not None else src_p.with_name(src_p.stem + ".angelo")
            return angelo_codec.encode_angelo_bundle_from_dir(
                src_p,
                out_file,
                bundle_mode="BUNDLE",
                main_member=main_member,
                zstd_level=zstd_level,
                verify=verify,
                overwrite=overwrite,
            )
        out_dir = Path(dst) if dst is not None else src_p.with_name(src_p.stem + "_blends")
        return angelo_codec.decode_angelo_bundle(
            src_p,
            out_dir,
            unpack_mode=umode,
            restore_zstd=rmode,
            verify_sha256=verify,
            overwrite=overwrite,
        )

    # Case 3: Input is a plain directory containing .blend / .angelo files -> pack into .angelo bundle or workspace dir
    if src_p.is_dir():
        if bmode == "SINGLE":
            raise ValueError("Cannot pack a directory with --bundle-mode single; use bundle, directory, or auto.")
        target_mode = "DIRECTORY" if bmode == "DIRECTORY" else "BUNDLE"
        default_name = src_p.name + ("_workspace.angelo" if target_mode == "DIRECTORY" else ".angelo")
        out_path = Path(dst) if dst is not None else src_p.with_name(default_name)
        if target_mode == "BUNDLE" and out_path.suffix.lower() not in (".angelo", ""):
            raise ValueError(f"Bundle output must end with .angelo, got: {out_path.name}")
        return angelo_codec.encode_angelo_bundle_from_dir(
            src_p,
            out_path,
            bundle_mode=target_mode,
            main_member=main_member,
            zstd_level=zstd_level,
            verify=verify,
            overwrite=overwrite,
        )

    # Case 4: Input is a single-scene .angelo file (ANGELO01) -> decode to stock .blend
    if analyzer.is_angelo_single_file_fast(src_p):
        if umode == "ANGELO_DIR":
            raise ValueError("Single-scene .angelo file cannot unpack with --unpack-mode angelo-dir.")
        out_blend = Path(dst) if dst is not None else src_p.with_suffix(".blend")
        if out_blend.exists() and out_blend.is_dir():
            out_blend = out_blend / (src_p.stem + ".blend")
        elif out_blend.suffix.lower() != ".blend":
            raise ValueError(f"Decoded single-scene output must end with .blend, got: {out_blend.name}")
        return angelo_codec.decode_angelo_file(
            src_p, out_blend, restore_zstd=rmode, verify_sha256=verify, overwrite=overwrite
        )

    # Case 5: Input is a single .blend file
    if dst is not None and Path(dst).suffix.lower() == ".blend":
        out_blend = Path(dst)
        if angelo_codec._paths_overlap(src_p, out_blend):
            raise ValueError(f"Output path cannot overwrite source file: {out_blend}")
        src_disk = src_p.stat().st_size
        raw_b, orig_enc = analyzer.read_blend_raw_bytes(src_p)
        _hsz, bhead_kind, _end, blend_ver = analyzer.parse_blend_header(raw_b)
        analyzer.parse_blend_blocks(raw_b, strict=True)
        bz = str(blend_zstd or "MAX").upper()
        if bz == "NONE":
            out_b = raw_b
            z_used = False
        elif bz == "SEEKABLE":
            out_b = angelo_codec.write_seekable_zstd_bytes(
                raw_b, frame_size=eff_seek_mb * 1024 * 1024, level=zstd_level
            )
            z_used = True
        else:
            out_b = angelo_codec.write_max_zstd_bytes(raw_b, level=zstd_level)
            z_used = True
        angelo_codec.atomic_write_bytes(out_blend, out_b, overwrite=overwrite)
        res = {
            "format": "blend",
            "stock_blender_compatible": True,
            "min_blender_version": analyzer.min_blender_version_for_blend(
                bhead_kind, blend_ver, zstd_compressed=z_used
            ),
            "source_path": str(src_p),
            "output_path": str(out_blend),
            "source_encoding": orig_enc,
            "source_disk_bytes": src_disk,
            "raw_blend_bytes": len(raw_b),
            "output_disk_bytes": len(out_b),
            "ratio_vs_raw": round(len(raw_b) / max(1, len(out_b)), 2),
            "ratio_vs_source_disk": round(src_disk / max(1, len(out_b)), 2),
            "content_lossy": False,
        }
        try:
            if src_p.resolve().parent != out_blend.resolve().parent:
                res["warnings"] = [
                    "Output folder differs from source folder: any '//' relative paths remain relative to the original folder."
                ]
        except OSError:
            pass
        return res

    out_ang = Path(dst) if dst is not None else src_p.with_suffix(".angelo")
    if bmode == "DIRECTORY":
        raw_b, _enc = analyzer.read_blend_raw_bytes(src_p)
        res = angelo_codec.encode_angelo_directory(
            [{"rel_path": src_p.name, "role": "main", "raw_blend": raw_b, "source_disk_bytes": src_p.stat().st_size}],
            out_ang,
            main_member=src_p.name,
            zstd_level=zstd_level,
            verify=verify,
            overwrite=overwrite,
        )
        res["source_path"] = str(src_p)
        return res
    if out_ang.exists() and out_ang.is_dir():
        out_ang = out_ang / (src_p.stem + ".angelo")
    elif out_ang.suffix.lower() != ".angelo":
        raise ValueError(f"Encoded .angelo output must end with .angelo, got: {out_ang.name}")
    if bmode == "BUNDLE":
        raw_b, _enc = analyzer.read_blend_raw_bytes(src_p)
        payload, meta = angelo_codec.encode_angelo_bundle_entries(
            [{"rel_path": src_p.name, "role": "main", "raw_blend": raw_b, "source_disk_bytes": src_p.stat().st_size}],
            main_member=src_p.name,
            zstd_level=zstd_level,
            verify=verify,
        )
        angelo_codec.atomic_write_bytes(out_ang, payload, overwrite=overwrite)
        meta["source_path"] = str(src_p)
        meta["output_path"] = str(out_ang)
        meta["content_lossy"] = False
        return meta
    return angelo_codec.encode_angelo_file(
        src_p, out_ang, zstd_level=zstd_level, verify=verify, overwrite=overwrite
    )


def build_parser(prog: str = "angelo-convert") -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Convert losslessly between stock .blend files/folders and compact .angelo single scenes or bundles "
            "(zero Blender/GPU required). Multi-scene .angelo bundles unpack to a folder."
        ),
    )
    p.add_argument("--format", choices=("json", "text"), default="json")
    sub = p.add_subparsers(dest="subcmd")

    pc = sub.add_parser("convert", help="Auto-detect and convert between .blend (file/folder) and .angelo (file/bundle)")
    pc.add_argument("input", help="Source .blend file, .angelo file/bundle, or project folder")
    pc.add_argument("output", nargs="?", default=None, help="Output file or folder (auto-derived if omitted)")
    pc.add_argument("--bundle-mode", choices=("auto", "single", "bundle", "directory"), default="auto")
    pc.add_argument("--unpack-mode", choices=("blend", "angelo-dir"), default="blend")
    pc.add_argument("--restore-zstd", choices=("stock", "max", "none"), default="stock")
    pc.add_argument("--blend-zstd", choices=("max", "seekable", "none"), default="max")
    pc.add_argument("--seek-frame-mb", type=int, default=angelo_codec.DEFAULT_SEEK_FRAME_MB)
    pc.add_argument("--level", type=int, default=19)
    pc.add_argument("--main", dest="main_member", default="", help="Explicit main scene rel_path when packing a folder")
    pc.add_argument("--force", "--overwrite", dest="force", action="store_true", help="Overwrite existing output file/folder")
    pc.add_argument("--no-verify", action="store_true")

    pi = sub.add_parser("inspect", help="Analyze byte composition & top assets of a .blend, .angelo, bundle, or folder")
    pi.add_argument("input", help="File or folder to inspect")

    pv = sub.add_parser("verify", help="Verify bit-exact SHA-256 integrity of a .angelo file, bundle, or workspace folder")
    pv.add_argument("input", help=".angelo file, bundle, or workspace folder to verify")
    pv.add_argument("--strict-manifest", action="store_true", help="Fail if workspace dir files drifted from angelo_bundle.json")

    return p


def _format_text(result: dict) -> str:
    fmt = result.get("format", "")
    lines = [f"format: {fmt}"]
    for k in (
        "source_path",
        "output_path",
        "main_output_path",
        "main_member",
        "member_count",
        "min_blender_version",
        "raw_blend_bytes",
        "raw_bytes",
        "disk_bytes",
        "angelo_bytes",
        "output_disk_bytes",
        "ratio_vs_raw",
        "ratio_vs_source_disk",
        "compression_ratio",
        "sha256",
        "sha256_verified",
        "manifest_in_sync",
        "valid",
    ):
        if k in result and result[k] not in (None, ""):
            lines.append(f"{k}: {result[k]}")
    owners = result.get("by_owner_bytes")
    if isinstance(owners, dict) and owners:
        raw_tot = max(1, int(result.get("raw_bytes") or sum(owners.values())))
        lines.append("breakdown:")
        for code, sz in list(owners.items())[:8]:
            lbl = _OWNER_LABELS.get(code, code)
            lines.append(f"  - {lbl}: {sz / 1e6:.2f} MB ({100.0 * sz / raw_tot:.1f}%)")
    top_assets = result.get("top_assets")
    if isinstance(top_assets, list) and top_assets:
        lines.append("top_assets:")
        for a in top_assets[:8]:
            lines.append(f"  - [{a.get('owner')}] {a.get('name')}: {a.get('mb', 0):.2f} MB ({a.get('pct', 0):.1f}%)")
    members = result.get("members")
    if isinstance(members, list) and members:
        lines.append(f"members ({len(members)}):")
        for m in members[:16]:
            lines.append(f"  - {m.get('rel_path')} ({m.get('role', 'scene')})")
        if len(members) > 16:
            lines.append(f"  ... +{len(members) - 16} more")
    if result.get("warnings"):
        lines.append("warnings:")
        for w in result["warnings"]:
            lines.append(f"  ! {w}")
    if result.get("recommendations"):
        lines.append("recommendations:")
        for rec in result["recommendations"]:
            lines.append(f"  - {rec}")
    return "\n".join(lines)


def _normalize_cli_argv(raw_argv: list[str]) -> list[str]:
    """Extract global ``--format`` (both ``--format json`` and ``--format=json``) and inject default ``convert``."""
    fmt_args: list[str] = []
    rest: list[str] = []
    i = 0
    while i < len(raw_argv):
        tok = raw_argv[i]
        if tok == "--format" and i + 1 < len(raw_argv):
            fmt_args = ["--format", raw_argv[i + 1]]
            i += 2
            continue
        if tok.startswith("--format="):
            fmt_args = ["--format", tok.split("=", 1)[1]]
            i += 1
            continue
        rest.append(tok)
        i += 1
    if rest and rest[0] not in ("convert", "inspect", "verify", "-h", "--help"):
        rest = ["convert", *rest]
    return [*fmt_args, *rest]


def run_cli(argv: list[str] | None = None, *, prog: str = "angelo-convert") -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    norm_argv = _normalize_cli_argv(raw_argv)

    parser = build_parser(prog=prog)
    args = parser.parse_args(norm_argv)
    if not args.subcmd:
        parser.print_help()
        return 2

    try:
        if args.subcmd == "inspect":
            res = analyzer.analyze_file(args.input)
        elif args.subcmd == "verify":
            res = angelo_codec.verify_angelo_file(args.input, strict_manifest=bool(args.strict_manifest))
        else:
            restore_map = {"stock": "STOCK_SEEKABLE", "max": "MAX", "none": "NONE"}
            unpack_map = {"blend": "BLEND", "angelo-dir": "ANGELO_DIR"}
            res = convert_path(
                args.input,
                args.output,
                bundle_mode=args.bundle_mode.upper(),
                unpack_mode=unpack_map[args.unpack_mode],
                restore_zstd=restore_map[args.restore_zstd],
                zstd_level=int(args.level),
                seek_frame_mb=int(args.seek_frame_mb),
                blend_zstd=args.blend_zstd.upper(),
                main_member=str(args.main_member or ""),
                verify=not bool(args.no_verify),
                overwrite=bool(args.force),
            )
    except ModuleNotFoundError as exc:
        msg = (
            f"Missing dependency '{exc.name}'. Run this converter using Angelo's bundled Python "
            f"(includes numpy & zstandard): {_bundled_python_hint()}"
        )
        err = {"ok": False, "code": "unavailable", "exit": 3, "retry": False, "message": msg, "error": msg}
        if args.format == "text":
            sys.stderr.write(f"error: {msg}\n")
        else:
            sys.stdout.write(json.dumps(err, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 3
    except FileExistsError as exc:
        err = {"ok": False, "code": "exists", "exit": 1, "retry": False, "message": str(exc), "error": str(exc)}
        if args.format == "text":
            sys.stderr.write(f"error: {exc}\n")
        else:
            sys.stdout.write(json.dumps(err, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 1
    except FileNotFoundError as exc:
        err = {"ok": False, "code": "not_found", "exit": 1, "retry": False, "message": str(exc), "error": str(exc)}
        if args.format == "text":
            sys.stderr.write(f"error: {exc}\n")
        else:
            sys.stdout.write(json.dumps(err, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 1
    except Exception as exc:
        err = {"ok": False, "code": "invalid", "exit": 1, "retry": False, "message": str(exc), "error": str(exc)}
        if args.format == "text":
            sys.stderr.write(f"error: {exc}\n")
        else:
            sys.stdout.write(json.dumps(err, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 1

    payload = {"ok": True, "code": "ok", "exit": 0, **res}
    if args.format == "text":
        sys.stdout.write(_format_text(res) + "\n")
    else:
        sys.stdout.write(json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(run_cli())
