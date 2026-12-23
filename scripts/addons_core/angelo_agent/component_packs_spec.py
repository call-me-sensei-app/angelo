# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Specification, path resolution, locale matching, and install checks for optional packs (v3.3.0).

Manifest parsing, Ed25519 signature verification, and URL allowlist live in
``component_packs_manifest`` and are re-exported here for callers.
"""

import ctypes
import json
import locale as _locale
import os
from pathlib import Path
import re
import sys

from . import product_env, shared_replace, update_feed
from .component_packs_manifest import (  # noqa: F401
    ALLOWED_HOSTS,
    DEFAULT_MANIFEST_PATH,
    LOOPBACK_HOSTS,
    MANIFEST_FORMAT,
    MAX_ARCHIVE_MEMBERS,
    MAX_ARCHIVE_UNPACKED_BYTES,
    MAX_ENVELOPE_BYTES,
    MAX_GPU_UNPACKED_BYTES,
    MAX_LOCALE_UNPACKED_BYTES,
    SIGNING_CONTEXT,
    cache_epoch,
    invalidate_caches,
    load_local_manifest,
    max_unpacked_bytes,
    parse_manifest,
    resolve_pack_url,
    validate_pack_entry,
    verify_manifest_envelope,
)

BUNDLED_LOCALE = "en_US"
DEFAULT_BLENDER_SERIES = "5.3"

_LOCALE_CODE_RE = re.compile(r"^[a-z]{2,3}(?:_[A-Za-z0-9]{2,8}){0,2}(?:@[A-Za-z0-9]{1,16})?$")
_GPU_PACK_RE = re.compile(r"^(cuda|hip)$")
_SAFE_PACK_ID_RE = re.compile(r"^[A-Za-z0-9_@.-]{1,48}$")
_KERNEL_FILE_RE = re.compile(r"^kernel_[A-Za-z0-9._-]+\.(?:cubin|ptx|fatbin|hipfb)(?:\.zst)?$")

GPU_PACK_IDS = ("cuda", "hip")
GPU_DEVICE_TO_PACK = {"CUDA": "cuda", "OPTIX": "cuda", "HIP": "hip"}
GPU_PACK_META = {
    "cuda": {
        "label": "NVIDIA GPU rendering (CUDA / OptiX)",
        "short_label": "NVIDIA rendering",
        "suffixes": (".cubin.zst", ".ptx.zst", ".cubin", ".ptx"),
        "prefixes": ("kernel_sm_", "kernel_compute_", "kernel_optix"),
    },
    "hip": {
        "label": "AMD GPU rendering (HIP / HIP RT)",
        "short_label": "AMD rendering",
        "suffixes": (".fatbin.zst", ".hipfb.zst", ".fatbin", ".hipfb"),
        "prefixes": ("kernel_gfx", "kernel_rt_gfx"),
    },
}


def current_blender_series():
    try:
        import bpy
        ver = getattr(getattr(bpy, "app", None), "version", None)
        if isinstance(ver, tuple) and len(ver) >= 2:
            return f"{int(ver[0])}.{int(ver[1])}"
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_BLENDER_SERIES


def offline_mode(environ=None, argv=None):
    """True when offline mode is active via env, CLI flags, or Blender's ``online_access``."""
    env = os.environ if environ is None else environ
    if str(env.get("ANGELO_OFFLINE") or "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    args = sys.argv if argv is None else argv
    if "--offline" in args or "--offline-mode" in args:
        return True
    if environ is None and argv is None:
        try:
            import bpy
            if getattr(getattr(bpy, "app", None), "online_access", True) is False:
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _default_user_components_root(platform=None):
    plat = sys.platform if platform is None else platform
    home = Path.home()
    if plat == "darwin":
        return home / "Library" / "Application Support" / "Angelo" / "components"
    if plat == "win32":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else (home / "AppData" / "Roaming")) / "Angelo Foundation" / "Angelo" / "components"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else (home / ".config")) / "angelo" / "components"


def root(environ=None):
    override, _ = product_env.lookup("COMPONENTS_DIR", environ)
    if override:
        return Path(os.path.normpath(os.path.expanduser(override)))
    try:
        import bpy
        user = bpy.utils.resource_path('USER')
        if user and os.path.isabs(user):
            return Path(os.path.normpath(os.path.join(os.path.dirname(os.path.normpath(user)), "components")))
    except Exception:  # noqa: BLE001
        pass
    return _default_user_components_root()


def locales_dir(base=None, environ=None):
    override, _ = product_env.lookup("LOCALES_DIR", environ)
    if base is None and override:
        return Path(os.path.normpath(os.path.expanduser(override)))
    parent = Path(os.path.normpath(os.fspath(base))) if base is not None else root(environ)
    return (parent / "locales") if parent is not None else None


def cycles_lib_dir(base=None, environ=None, series=None):
    override, _ = product_env.lookup("CYCLES_KERNELS_DIR", environ)
    if base is None and override:
        return Path(os.path.normpath(os.path.expanduser(override)))
    parent = Path(os.path.normpath(os.fspath(base))) if base is not None else root(environ)
    if parent is None:
        return None
    return parent / "cycles" / str(series or current_blender_series()) / "lib"


def all_effective_roots(environ=None):
    out = []
    for candidate in (root(environ), locales_dir(environ=environ), cycles_lib_dir(environ=environ)):
        if candidate is not None and candidate not in out:
            out.append(candidate)
    return out


def bundled_locales_dir():
    try:
        import bpy
        found = bpy.utils.system_resource('DATAFILES', path="locale")
        return Path(found) if found else None
    except Exception:  # noqa: BLE001
        return None


def bundled_cycles_lib_dir():
    try:
        import cycles
        return Path(cycles.__file__).resolve().parent / "lib"
    except Exception:  # noqa: BLE001
        return None


def normalize_locale_code(raw):
    """Normalize an OS or Blender locale tag while preserving ``en_GB`` and ``@modifier`` case."""
    text = str(raw or "").strip()
    if not text:
        return BUNDLED_LOCALE
    modifier = ""
    if "@" in text:
        text, modifier = text.split("@", 1)
        modifier = "@" + modifier.split(".", 1)[0].strip().lower()
    text = text.split(".", 1)[0].replace("-", "_").strip()
    if not text or text.upper() in {"C", "POSIX", "DEFAULT", "AUTOMATIC"}:
        return BUNDLED_LOCALE
    low = text.lower()
    if low in {"en", "en_us"}:
        return BUNDLED_LOCALE
    if low == "en_gb":
        return "en_GB"
    if low in {"zh_cn", "zh_sg", "zh_hans", "zh_hans_cn"}:
        return "zh_HANS"
    if low in {"zh_tw", "zh_hk", "zh_mo", "zh_hant", "zh_hant_tw"}:
        return "zh_HANT"
    parts = [p for p in text.split("_") if p]
    if not parts:
        return BUNDLED_LOCALE
    if len(parts) == 1:
        return parts[0].lower() + modifier
    return parts[0].lower() + "_" + parts[1].upper() + modifier


def _locale_candidates(code):
    norm = normalize_locale_code(code)
    cands = [norm]
    if "@" in norm:
        base, mod = norm.split("@", 1)
        if "_" in base:
            lang = base.split("_", 1)[0]
            for c in (f"{lang}@{mod}", base, lang):
                if c not in cands:
                    cands.append(c)
        elif base not in cands:
            cands.append(base)
    elif "_" in norm:
        lang = norm.split("_", 1)[0]
        if lang not in cands:
            cands.append(lang)
    return cands


def resolve_manifest_locale(code, locales_map):
    if not isinstance(locales_map, dict) or not locales_map:
        return None
    for cand in _locale_candidates(code):
        if cand in locales_map:
            return cand
    return None


def canonical_pack_id(kind, pack_id, manifest=None, platform_key=None):
    k = str(kind or "").strip().lower()
    if k not in {"locales", "gpu"}:
        raise ValueError(f"Unknown component kind: {kind!r}")
    raw = str(pack_id or "").strip()
    if not raw or ".." in raw or "/" in raw or "\\" in raw or not _SAFE_PACK_ID_RE.fullmatch(raw):
        raise ValueError(f"Invalid component pack identifier: {pack_id!r}")
    if k == "locales":
        norm = normalize_locale_code(raw)
        if isinstance(manifest, dict):
            matched = resolve_manifest_locale(norm, manifest.get("locales") or {})
            if matched is not None:
                return matched
        if not _LOCALE_CODE_RE.fullmatch(norm):
            raise ValueError(f"Invalid locale pack identifier: {pack_id!r}")
        return norm
    low = raw.lower()
    if not _GPU_PACK_RE.fullmatch(low):
        raise ValueError(f"Invalid GPU pack identifier: {pack_id!r}")
    return low


def detect_os_locale(environ=None):
    if environ is None:
        try:
            import bpy
            bl_loc = getattr(getattr(getattr(bpy, "app", None), "translations", None), "locale", None)
            if bl_loc and str(bl_loc).upper() not in {"DEFAULT", "C", "POSIX"}:
                return normalize_locale_code(bl_loc)
        except Exception:  # noqa: BLE001
            pass
    env = os.environ if environ is None else environ
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = env.get(key)
        if val:
            code = normalize_locale_code(val)
            if code:
                return code
    if sys.platform == "win32" and environ is None:
        try:
            buf = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, len(buf)):
                return normalize_locale_code(buf.value)
        except Exception:  # noqa: BLE001
            pass
    try:
        loc, _enc = _locale.getlocale()
        if loc and " " not in loc and len(loc.split("_", 1)[0]) <= 3:
            return normalize_locale_code(loc)
    except Exception:  # noqa: BLE001
        pass
    return BUNDLED_LOCALE


def _read_receipt(folder, kind, pack_id):
    if folder is None:
        return None
    path = Path(folder) / ".installed" / f"{kind}_{pack_id}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(shared_replace.read_text(path))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _receipt_verified(folder, target_root, kind, pack_id, entry=None, manifest_version="", manifest_series=""):
    receipt = _read_receipt(folder, kind, pack_id)
    if receipt is None:
        return None
    if isinstance(entry, dict):
        if receipt.get("sha256") != entry.get("sha256"):
            return False
        if manifest_series and receipt.get("blender_series") and receipt["blender_series"] != manifest_series:
            return False
        if manifest_version and receipt.get("version") and receipt["version"] != manifest_version:
            return False
    files = list(receipt.get("files") or ())
    if not files:
        return False
    for rel in files:
        safe = safe_archive_member(rel, kind)
        if not safe:
            return False
        fp = Path(target_root) / safe
        if not (fp.is_file() and not fp.is_symlink()):
            return False
    return True


def locale_installed(code, *, bundled_dir=None, base=None, environ=None, manifest=None):
    norm = normalize_locale_code(code)
    if norm == BUNDLED_LOCALE:
        return True
    bdir = bundled_dir if bundled_dir is not None else bundled_locales_dir()
    if bdir:
        for cand in _locale_candidates(norm):
            mo = Path(bdir) / cand / "LC_MESSAGES" / "blender.mo"
            if mo.is_file() and not mo.is_symlink():
                return True
    cdir = locales_dir(base=base, environ=environ)
    if not cdir:
        return False
    folder = Path(base) if base is not None else root(environ)
    m_locales = (manifest or {}).get("locales") if isinstance(manifest, dict) else None
    matched = resolve_manifest_locale(norm, m_locales) if m_locales else None
    entry = m_locales.get(matched) if (m_locales and matched) else None
    for cand in ([matched] if matched else []) + _locale_candidates(norm):
        rec_ok = _receipt_verified(
            folder, cdir, "locales", cand, entry=entry,
            manifest_version=(manifest or {}).get("version", "") if isinstance(manifest, dict) else "",
            manifest_series=(manifest or {}).get("blender_series", "") if isinstance(manifest, dict) else "",
        )
        if rec_ok is True:
            return True
        if rec_ok is False:
            return False
    for cand in _locale_candidates(norm):
        mo = Path(cdir) / cand / "LC_MESSAGES" / "blender.mo"
        if mo.is_file() and not mo.is_symlink():
            return True
    return False


def gpu_pack_for_device(compute_device_type):
    return GPU_DEVICE_TO_PACK.get(str(compute_device_type or "").upper())


def classify_kernel_filename(filename):
    name = os.path.basename(str(filename or ""))
    if not _KERNEL_FILE_RE.fullmatch(name):
        return None
    for pack_id, meta in GPU_PACK_META.items():
        if name.startswith(meta["prefixes"]) and name.endswith(meta["suffixes"]):
            return pack_id
    return None


def _dir_has_gpu_kernels(folder, meta):
    try:
        if not folder or not Path(folder).is_dir():
            return False
        for item in Path(folder).iterdir():
            if item.is_file() and not item.is_symlink():
                if item.name.endswith(meta["suffixes"]) and item.name.startswith(meta["prefixes"]):
                    return True
    except OSError:
        return False
    return False


def gpu_pack_installed(pack_id, *, platform=None, bundled_lib=None, base=None, environ=None,
                       manifest=None, platform_key=None):
    plat = sys.platform if platform is None else platform
    if plat == "darwin":
        return True
    pid = str(pack_id or "").lower()
    meta = GPU_PACK_META.get(pid)
    if meta is None:
        return False
    blib = bundled_lib if bundled_lib is not None else bundled_cycles_lib_dir()
    if blib and _dir_has_gpu_kernels(blib, meta):
        return True
    series = (manifest or {}).get("blender_series") if isinstance(manifest, dict) else None
    clib = cycles_lib_dir(base=base, environ=environ, series=series)
    if not clib:
        return False
    folder = Path(base) if base is not None else root(environ)
    pkey = platform_key or update_feed.platform_key()
    entry = ((manifest or {}).get("gpu") or {}).get(pkey, {}).get(pid) if isinstance(manifest, dict) else None
    rec_ok = _receipt_verified(
        folder, clib, "gpu", pid, entry=entry,
        manifest_version=(manifest or {}).get("version", "") if isinstance(manifest, dict) else "",
        manifest_series=(manifest or {}).get("blender_series", "") if isinstance(manifest, dict) else "",
    )
    if rec_ok is True:
        return True
    if rec_ok is False:
        return False
    if entry and entry.get("files"):
        return all((Path(clib) / f).is_file() and not (Path(clib) / f).is_symlink() for f in entry["files"])
    return _dir_has_gpu_kernels(clib, meta)


def missing_gpu_packs(*, platform=None, platform_key=None, base=None, environ=None):
    plat = sys.platform if platform is None else platform
    if plat == "darwin":
        return []
    manifest = load_local_manifest(environ=environ)
    pkey = platform_key or update_feed.platform_key()
    vendors = (manifest.get("gpu") or {}).get(pkey) or {}
    out = []
    for pid, entry in vendors.items():
        if not gpu_pack_installed(pid, platform=plat, base=base, environ=environ,
                                  manifest=manifest, platform_key=pkey):
            meta = GPU_PACK_META.get(pid, {})
            out.append({"pack_id": pid, "label": meta.get("label", pid.upper()), "size": int(entry.get("size") or 0)})
    return out


def safe_archive_member(member_name, kind):
    raw = str(member_name or "").replace("\\", "/")
    if not raw or raw.startswith("/") or ":" in raw:
        return None
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    if kind == "locales":
        if len(parts) != 3:
            return None
        lang, lc_dir, fname = parts
        if not _LOCALE_CODE_RE.fullmatch(lang) or lc_dir != "LC_MESSAGES" or fname not in {"blender.mo", "angelo.mo"}:
            return None
        return "/".join(parts)
    if kind == "gpu":
        if len(parts) != 1:
            return None
        return parts[0] if classify_kernel_filename(parts[0]) is not None else None
    return None
