#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build, sign, verify, inspect, and headlessly install optional component packs (v3.3.0).

Core Angelo features (OpenUSD, Cycles OSL, OCCT CAD, Codex, studios, Intel oneAPI) stay
100% bundled and offline. Only truly per-machine optional payloads are packaged:
  - UI locale packs (non-English ``.mo`` catalogs across macOS, Windows, Linux)
  - Cycles GPU kernel packs (NVIDIA CUDA/OptiX and AMD HIP/HIP RT on Windows & Linux)

Exit codes (for CI & headless coding agents):
  0 = success
  2 = offline / policy restricted
  3 = manifest, signature, or integrity verification failure
  4 = network, missing pack, or I/O failure
"""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[2]
ADDONS_ROOT = REPO_ROOT / "scripts" / "addons_core"
IDENTITY_PATH = REPO_ROOT / "scripts" / "modules" / "angelo_identity.json"
DEFAULT_BASE_URL_PREFIX = "https://downloads.angelo.studio/components"
_LOCALE_CODE_RE = re.compile(r"^[a-z]{2,3}(?:_[A-Za-z0-9]{2,8}){0,2}(?:@[A-Za-z0-9]{1,16})?$")
_KERNEL_FILE_RE = re.compile(r"^kernel_[A-Za-z0-9._-]+\.(?:cubin|ptx|fatbin|hipfb)(?:\.zst)?$")

GPU_PACK_RULES = {
    "cuda": {
        "name": "NVIDIA GPU rendering (CUDA / OptiX)",
        "prefixes": ("kernel_sm_", "kernel_compute_", "kernel_optix"),
        "suffixes": (".cubin.zst", ".ptx.zst", ".cubin", ".ptx"),
    },
    "hip": {
        "name": "AMD GPU rendering (HIP / HIP RT)",
        "prefixes": ("kernel_gfx", "kernel_rt_gfx"),
        "suffixes": (".fatbin.zst", ".hipfb.zst", ".fatbin", ".hipfb"),
    },
}


def default_app_version():
    """Read Angelo's product version dynamically from ``scripts/modules/angelo_identity.json``."""
    try:
        doc = json.loads(IDENTITY_PATH.read_text(encoding="utf-8"))
        label = str((doc.get("version") or {}).get("label") or "").strip()
        if label:
            return label
    except (OSError, ValueError):
        pass
    return "3.3.0"


def classify_kernel(filename):
    name = os.path.basename(filename)
    if not _KERNEL_FILE_RE.fullmatch(name):
        return None
    for pack_id, rule in GPU_PACK_RULES.items():
        if name.startswith(rule["prefixes"]) and name.endswith(rule["suffixes"]):
            return pack_id
    return None


def find_version_root(install_root):
    root = Path(install_root).resolve()
    candidates = [root, root / "Contents" / "Resources"]
    for base in candidates:
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if child.is_dir() and re.fullmatch(r"\d+\.\d+", child.name):
                if (child / "datafiles").is_dir() or (child / "scripts").is_dir():
                    return child, child.name
    raise FileNotFoundError(f"Could not find Blender version directory under {install_root}")


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(256 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _write_deterministic_zip(zip_path, entries, *, compression):
    """Write a cross-platform bit-identical zip archive (identical SHA-256 on macOS/Windows/Linux)."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=compression, compresslevel=6) as zf:
        for arcname, src_path in sorted(entries, key=lambda pair: pair[0]):
            info = zipfile.ZipInfo(filename=arcname, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = compression
            info.create_system = 3  # Unix mode across all hosts so SHA-256 never drifts per OS.
            info.external_attr = 0o100644 << 16
            zf.writestr(info, Path(src_path).read_bytes())
    return _sha256_file(zip_path), zip_path.stat().st_size


def _sign_manifest_payload(payload_bytes, *, key_hex, key_id):
    if str(ADDONS_ROOT) not in sys.path:
        sys.path.insert(0, str(ADDONS_ROOT))
    from angelo_agent import component_packs_spec as spec, ed25519
    seed = bytes.fromhex(key_hex.strip())
    sig = ed25519.sign(seed, spec.SIGNING_CONTEXT + payload_bytes)
    return {
        "format": spec.MANIFEST_FORMAT,
        "version": 1,
        "key_id": str(key_id),
        "payload": base64.b64encode(payload_bytes).decode("ascii"),
        "signature": base64.b64encode(sig).decode("ascii"),
    }


def pack_components(install_root, out_dir, *, version=None, base_url=None, platform_key="linux-x64",
                    strip_locales=False, strip_gpu_kernels=False, write_addon_manifest=False,
                    allow_empty=False, sign_key_hex="", sign_key_id=""):
    ver = version or default_app_version()
    url_base = (base_url or f"{DEFAULT_BASE_URL_PREFIX}/{ver}").rstrip("/")
    ver_root, series = find_version_root(install_root)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    manifest = {
        "schema": 1,
        "version": ver,
        "blender_series": series,
        "locales": {},
        "gpu": {},
    }
    stats = {"locales_packed": 0, "gpu_packs": 0, "stripped_bytes": 0}
    to_strip = []

    locale_root = ver_root / "datafiles" / "locale"
    if locale_root.is_dir():
        for lang_dir in sorted(locale_root.iterdir()):
            if not lang_dir.is_dir() or lang_dir.name == "en_US":
                continue
            if not _LOCALE_CODE_RE.fullmatch(lang_dir.name):
                continue
            lc_dir = lang_dir / "LC_MESSAGES"
            if not lc_dir.is_dir():
                continue
            mo_files = [
                (f"{lang_dir.name}/LC_MESSAGES/{mo.name}", mo)
                for mo in sorted(lc_dir.iterdir())
                if mo.is_file() and mo.name in {"blender.mo", "angelo.mo"}
            ]
            if not mo_files:
                continue
            tmp_zip = out / "locales" / series / f"{lang_dir.name}.tmp.zip"
            sha, size = _write_deterministic_zip(tmp_zip, mo_files, compression=zipfile.ZIP_DEFLATED)
            arc_name = f"{lang_dir.name}-{sha[:12]}.zip"
            final_zip = out / "locales" / series / arc_name
            os.replace(tmp_zip, final_zip)
            manifest["locales"][lang_dir.name] = {
                "url": f"{url_base}/locales/{series}/{arc_name}",
                "sha256": sha,
                "size": size,
                "files": [arc for arc, _ in mo_files],
            }
            stats["locales_packed"] += 1
            if strip_locales:
                to_strip.append(("dir", lang_dir, sum(p.stat().st_size for _, p in mo_files)))

    cycles_lib = ver_root / "scripts" / "addons_core" / "cycles" / "lib"
    if cycles_lib.is_dir() and not platform_key.startswith("macos"):
        grouped = {pid: [] for pid in GPU_PACK_RULES}
        for item in sorted(cycles_lib.iterdir()):
            if not item.is_file() or item.is_symlink():
                continue
            pid = classify_kernel(item.name)
            if pid is not None:
                grouped[pid].append((item.name, item))
        plat_map = {}
        for pid, entries in grouped.items():
            if not entries:
                continue
            tmp_zip = out / "cycles" / series / platform_key / f"{pid}.tmp.zip"
            sha, size = _write_deterministic_zip(tmp_zip, entries, compression=zipfile.ZIP_STORED)
            arc_name = f"{pid}-{sha[:12]}.zip"
            final_zip = out / "cycles" / series / platform_key / arc_name
            os.replace(tmp_zip, final_zip)
            plat_map[pid] = {
                "name": GPU_PACK_RULES[pid]["name"],
                "url": f"{url_base}/cycles/{series}/{platform_key}/{arc_name}",
                "sha256": sha,
                "size": size,
                "files": [arc for arc, _ in entries],
            }
            stats["gpu_packs"] += 1
            if strip_gpu_kernels:
                for _, src in entries:
                    to_strip.append(("file", src, src.stat().st_size))
        if plat_map:
            manifest["gpu"][platform_key] = plat_map

    addon_manifest = ver_root / "scripts" / "addons_core" / "angelo_agent" / "component_packs_manifest.json"
    empty_pack = not manifest["locales"] and not manifest["gpu"]
    if empty_pack and not allow_empty and addon_manifest.is_file():
        try:
            existing = json.loads(addon_manifest.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and (existing.get("locales") or existing.get("gpu") or existing.get("signature")):
                raise RuntimeError(
                    "Refusing to overwrite a populated component manifest with an empty pack "
                    "(install tree appears already stripped; pass --allow-empty to force)."
                )
        except (OSError, ValueError):
            pass

    payload_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if sign_key_hex:
        if not sign_key_id:
            raise ValueError("--sign-key-id is required when signing the manifest")
        output_text = json.dumps(
            _sign_manifest_payload(payload_bytes, key_hex=sign_key_hex, key_id=sign_key_id),
            indent=2, sort_keys=True,
        ) + "\n"
    else:
        output_text = payload_bytes.decode("utf-8")

    manifest_path = out / "manifest.json"
    manifest_path.write_text(output_text, encoding="utf-8")
    if write_addon_manifest:
        if not addon_manifest.parent.is_dir():
            raise FileNotFoundError(f"Missing angelo_agent directory in install root: {addon_manifest.parent}")
        addon_manifest.write_text(output_text, encoding="utf-8")

    # Strip original payloads ONLY after archives and manifest are safely committed.
    for kind, path, nbytes in to_strip:
        if kind == "dir":
            shutil.rmtree(path)
        else:
            path.unlink()
        stats["stripped_bytes"] += nbytes

    return {"manifest_path": str(manifest_path), "manifest": manifest, "signed": bool(sign_key_hex), "stats": stats}


def _import_agent_packs():
    if str(ADDONS_ROOT) not in sys.path:
        sys.path.insert(0, str(ADDONS_ROOT))
    from angelo_agent import component_packs_download as dl, component_packs_spec as spec, system_readiness
    return spec, dl, system_readiness


def _emit(payload, *, as_json=True):
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(payload.get("summary") or json.dumps(payload))


def _cmd_status(args):
    spec, _dl, readiness = _import_agent_packs()
    env = dict(os.environ)
    if args.manifest:
        env["ANGELO_COMPONENTS_MANIFEST"] = str(Path(args.manifest).resolve())
    if args.target_dir:
        env["ANGELO_COMPONENTS_DIR"] = str(Path(args.target_dir).resolve())
    if args.allow_unsigned:
        env["ANGELO_COMPONENTS_ALLOW_UNSIGNED"] = "1"
    snap = readiness.components_readiness(environ=env, base=args.target_dir, platform_key=args.platform)
    _emit(snap, as_json=True)
    return 0


def _cmd_verify(args):
    spec, _dl, _readiness = _import_agent_packs()
    env = dict(os.environ)
    if args.manifest:
        env["ANGELO_COMPONENTS_MANIFEST"] = str(Path(args.manifest).resolve())
    if args.allow_unsigned:
        env["ANGELO_COMPONENTS_ALLOW_UNSIGNED"] = "1"
    manifest = spec.load_local_manifest(environ=env)
    out = Path(args.out_dir).resolve()
    problems = []
    checked = 0
    for code, entry in (manifest.get("locales") or {}).items():
        rel = Path("locales") / (manifest.get("blender_series") or "5.3") / os.path.basename(entry["url"])
        cand = out / rel
        if not cand.is_file():
            cand = out / "locales" / os.path.basename(entry["url"])
        checked += 1
        if not cand.is_file():
            problems.append(f"missing locale archive: {code} ({cand})")
        elif _sha256_file(cand) != entry["sha256"] or cand.stat().st_size != entry["size"]:
            problems.append(f"checksum/size mismatch: locales:{code}")
    for pkey, vendors in (manifest.get("gpu") or {}).items():
        for vid, entry in vendors.items():
            rel = Path("cycles") / (manifest.get("blender_series") or "5.3") / pkey / os.path.basename(entry["url"])
            cand = out / rel
            if not cand.is_file():
                cand = out / "cycles" / pkey / os.path.basename(entry["url"])
            checked += 1
            if not cand.is_file():
                problems.append(f"missing gpu archive: {pkey}:{vid} ({cand})")
            elif _sha256_file(cand) != entry["sha256"] or cand.stat().st_size != entry["size"]:
                problems.append(f"checksum/size mismatch: gpu:{pkey}:{vid}")
    ok = not problems and (checked > 0 or args.allow_empty)
    if not checked and not args.allow_empty:
        problems.append("manifest contains zero component entries")
    _emit({"ok": ok, "checked": checked, "signed": bool(manifest.get("signed")), "problems": problems})
    return 0 if ok else 3


def _cmd_install(args):
    spec, dl, _readiness = _import_agent_packs()
    env = dict(os.environ)
    if args.offline:
        env["ANGELO_OFFLINE"] = "1"
    if args.manifest:
        env["ANGELO_COMPONENTS_MANIFEST"] = str(Path(args.manifest).resolve())
    if args.base_url:
        env["ANGELO_COMPONENTS_URL"] = args.base_url
    if args.allow_unsigned:
        env["ANGELO_COMPONENTS_ALLOW_UNSIGNED"] = "1"
    if args.offline and not args.offline_dir:
        _emit({"ok": False, "code": "offline", "error": "Offline mode active; supply --offline-dir <dir> to install locally."})
        return 2
    manifest = spec.load_local_manifest(environ=env)
    installed = dl.install_cli_specs(
        args.specs, manifest=manifest, base=args.target_dir,
        platform_key=args.platform, environ=env, offline_dir=args.offline_dir,
    )
    _emit({"ok": True, "installed": installed})
    return 0


def _cmd_remove(args):
    spec, dl, _readiness = _import_agent_packs()
    env = dict(os.environ)
    if args.manifest:
        env["ANGELO_COMPONENTS_MANIFEST"] = str(Path(args.manifest).resolve())
    if args.allow_unsigned:
        env["ANGELO_COMPONENTS_ALLOW_UNSIGNED"] = "1"
    manifest = spec.load_local_manifest(environ=env)
    removed = []
    for item in args.specs:
        kind, pid = item.split(":", 1)
        freed = dl.remove(kind.strip().lower(), pid.strip(), base=args.target_dir, environ=env, manifest=manifest)
        removed.append({"spec": item, "freed_bytes": freed})
    _emit({"ok": True, "removed": removed})
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Manage Angelo optional component packs.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pack = sub.add_parser("pack", help="Build deterministic component pack zips and manifest from an install tree")
    p_pack.add_argument("install_root")
    p_pack.add_argument("--out-dir", required=True)
    p_pack.add_argument("--version", default=None)
    p_pack.add_argument("--base-url", default=None)
    p_pack.add_argument("--platform", default="linux-x64")
    p_pack.add_argument("--strip-locales", action="store_true")
    p_pack.add_argument("--strip-gpu-kernels", action="store_true")
    p_pack.add_argument("--write-addon-manifest", action="store_true")
    p_pack.add_argument("--allow-empty", action="store_true")
    p_pack.add_argument("--sign-key-hex", default=os.environ.get("ANGELO_COMPONENT_SIGN_KEY_HEX", ""))
    p_pack.add_argument("--sign-key-file", default="")
    p_pack.add_argument("--sign-key-id", default=os.environ.get("ANGELO_COMPONENT_SIGN_KEY_ID", ""))

    for name in ("list", "status"):
        p_st = sub.add_parser(name, help="Inspect installed and available optional component packs (JSON)")
        p_st.add_argument("--manifest", default=None)
        p_st.add_argument("--target-dir", default=None)
        p_st.add_argument("--platform", default=None)
        p_st.add_argument("--allow-unsigned", action="store_true")
        p_st.add_argument("--json", action="store_true", default=True)

    p_ver = sub.add_parser("verify", help="Verify manifest signature and archive SHA-256 checksums")
    p_ver.add_argument("--manifest", required=True)
    p_ver.add_argument("--out-dir", required=True)
    p_ver.add_argument("--allow-unsigned", action="store_true")
    p_ver.add_argument("--allow-empty", action="store_true")

    p_inst = sub.add_parser("install", help="Headlessly install packs (e.g. locales:ja gpu:cuda locales:all)")
    p_inst.add_argument("specs", nargs="+")
    p_inst.add_argument("--manifest", default=None)
    p_inst.add_argument("--target-dir", default=None)
    p_inst.add_argument("--base-url", default=None)
    p_inst.add_argument("--platform", default=None)
    p_inst.add_argument("--offline", action="store_true")
    p_inst.add_argument("--offline-dir", default=None)
    p_inst.add_argument("--allow-unsigned", action="store_true")

    p_rm = sub.add_parser("remove", help="Remove installed optional packs")
    p_rm.add_argument("specs", nargs="+")
    p_rm.add_argument("--manifest", default=None)
    p_rm.add_argument("--target-dir", default=None)
    p_rm.add_argument("--allow-unsigned", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "pack":
            key_hex = args.sign_key_hex
            if not key_hex and args.sign_key_file:
                key_hex = Path(args.sign_key_file).read_text(encoding="utf-8").strip()
            res = pack_components(
                args.install_root, args.out_dir, version=args.version, base_url=args.base_url,
                platform_key=args.platform, strip_locales=args.strip_locales,
                strip_gpu_kernels=args.strip_gpu_kernels, write_addon_manifest=args.write_addon_manifest,
                allow_empty=args.allow_empty, sign_key_hex=key_hex, sign_key_id=args.sign_key_id,
            )
            _emit({"ok": True, "manifest_path": res["manifest_path"], "signed": res["signed"], "stats": res["stats"]})
            return 0
        if args.cmd in {"list", "status"}:
            return _cmd_status(args)
        if args.cmd == "verify":
            return _cmd_verify(args)
        if args.cmd == "install":
            return _cmd_install(args)
        if args.cmd == "remove":
            return _cmd_remove(args)
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "code", None)
        if code == "offline":
            rc = 2
        elif code in {"digest", "protocol", "size"} or isinstance(exc, ValueError):
            rc = 3
        else:
            rc = 4
        _emit({"ok": False, "code": code or type(exc).__name__, "error": str(exc)})
        return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
