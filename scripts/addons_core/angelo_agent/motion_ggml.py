# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Universal local GGML (kimodo.cpp) motion engine and verified local pack import (NO_NUMPY_OK).

Unlocks local Motion from Words on Apple Silicon Macs (Metal/CPU), AMD & Intel GPUs (Vulkan/CPU),
and 8-16 GB RAM PCs using quantized GGUF text-encoder weights (~5.6 GB total vs ~23.5 GB PyTorch CUDA),
with fail-closed SHA-256 verification, symlink containment, transactional swap, and explicit licence consent.
"""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil

from . import motion_models, owned_paths
from .motion_ggml_import import import_ggml_bundle, import_local_pack   # noqa: F401 - re-exported public API

GGML_PLATFORMS = frozenset({
    ("darwin", "arm64"),
    ("win32", "amd64"),
    ("win32", "x86_64"),
    ("linux", "x86_64"),
})
GGML_MIN_MACOS = (14, 0)
GGML_MIN_RAM_GB = 8.0
GGML_PACK_GB = 5.6
GGML_RUNTIME_GB = 0.25
GGML_DEFAULT_CHUNK = 8
GGML_MAGIC = b"GGUF"
GGML_BANNED_NAMES = ("smplx", "smpl-x", "seed", "g1", "sample")
GGML_MANIFEST = "manifest.json"
GGML_INSTALL_RECORD = "ggml_installed.json"
BINARY_NAMES = (
    "kmd-generate", "kmd-generate.exe",
    "kimodo-cli", "kimodo-cli.exe",
    "kimodo-worker", "kimodo-worker.exe",
    "kimodo", "kimodo.exe",
)
LIBRARY_NAMES = ("libkimodo.dylib", "libkimodo.so", "kimodo.dll")
TOKENIZER_NAMES = ("tokenizer.gguf", "tokenizer.json", "tokenizer.model")
_SOFTWARE_VK_ICDS = ("lvp_icd", "lavapipe", "swiftshader")
SHA_BLOCK = 1 << 20
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")


class GGMLImportError(Exception):
    def __init__(self, code, detail=""):
        super().__init__("%s: %s" % (code, detail) if detail else code)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class GGMLBundle:
    ok: bool
    root: str
    binary: str = ""
    library: str = ""
    text_encoder: str = ""
    motion_model: str = ""
    tokenizer: str = ""
    licences: tuple = ()
    errors: tuple = ()
    supports_constraints: bool = False
    supports_multi_prompt: bool = False
    total_bytes: int = 0
    backend_hint: str = "cpu"


def ggml_root(base):
    """Where a verified local kimodo.cpp GGML bundle lives under Angelo's motion folder."""
    return Path(base) / "ggml"


def ggml_licences():
    """Commercial-output licences required before importing or running Kimodo GGML weights."""
    return motion_models.pack_licences("kimodo")


def contains_banned_model_name(name):
    """Refuse non-commercial or unsupported checkpoints (matches motion_models policy)."""
    low = str(name or "").lower()
    return any(banned in low for banned in GGML_BANNED_NAMES)


def is_gguf_file(path):
    """True when ``path`` is a regular non-symlink file starting with the GGUF magic header."""
    try:
        p = Path(path)
        if p.is_symlink() or not p.is_file() or p.stat().st_size < 16:
            return False
        with open(p, "rb") as handle:
            return handle.read(4) == GGML_MAGIC
    except OSError:
        return False


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(SHA_BLOCK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _is_sha256_hex(value):
    return isinstance(value, str) and len(value) == 64 and all(c in _HEX_CHARS for c in value)


def _within_root(path, root_resolved):
    try:
        if path.is_symlink():
            return False
        return path.resolve().is_relative_to(root_resolved)
    except OSError:
        return False


def recommended_chunk_layers(vram_gb=0.0, platform="", ram_gb=16.0):
    """Chunk count for kimodo.cpp's KIMODO_TEXT_LAYER_CHUNK to stay inside consumer VRAM/RAM."""
    if platform == "darwin":
        return 8 if float(ram_gb) >= 16.0 else 4
    vram = float(vram_gb or 0.0)
    if vram >= 8.0:
        return 8
    if vram >= 4.0:
        return 4
    return 2


def detect_ggml_backend(facts):
    """Choose the best GGML compute backend for ``facts`` (Metal on Apple Silicon, Vulkan on GPU PCs, else CPU)."""
    if facts.platform == "darwin" and facts.machine == "arm64":
        return "metal"
    if facts.platform in ("win32", "linux"):
        if facts.gpus or _vulkan_icd_present(facts.platform):
            return "vulkan"
    return "cpu"


def _vulkan_icd_present(platform_name):
    if platform_name == "linux":
        for folder in ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d"):
            try:
                for icd in Path(folder).glob("*.json"):
                    if not any(sw in icd.name.lower() for sw in _SOFTWARE_VK_ICDS):
                        return True
            except OSError:
                continue
        return False
    if platform_name == "win32":
        root = os.environ.get("SystemRoot", r"C:\Windows")
        return (Path(root) / "System32" / "vulkan-1.dll").exists()
    return False


def _find_first(folder, root_resolved, names):
    for name in names:
        for cand in (folder / name, folder / "bin" / name):
            if cand.is_file() and _within_root(cand, root_resolved):
                return cand
    return None


def _safe_walk_files(root, root_resolved):
    files, symlinks = [], []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        for d in list(dirnames):
            cand = dp / d
            if cand.is_symlink() or not _within_root(cand, root_resolved):
                symlinks.append(cand.relative_to(root).as_posix())
                dirnames.remove(d)
        for f in filenames:
            cand = dp / f
            if cand.is_symlink() or not _within_root(cand, root_resolved):
                symlinks.append(cand.relative_to(root).as_posix())
            elif cand.is_file():
                files.append(cand)
    return sorted(files), sorted(symlinks)


def _classify_models(all_files):
    """Locate (text_encoder, motion_model, errors) among regular contained files."""
    errors = []
    ggufs = [p for p in all_files if p.suffix.lower() == ".gguf" and p.name.lower() != "tokenizer.gguf"]
    safetensors = [p for p in all_files if p.suffix.lower() == ".safetensors"]
    for candidate in ggufs + safetensors:
        if contains_banned_model_name(candidate.name):
            errors.append("banned_model:" + candidate.name)
    text_encoder = motion_model = None
    for path in ggufs:
        low = path.name.lower()
        if any(tag in low for tag in ("llama", "text", "llm2vec", "encoder")):
            if text_encoder is None:
                text_encoder = path
        elif any(tag in low for tag in ("soma", "motion", "kimodo")):
            if motion_model is None:
                motion_model = path
    if text_encoder is None and ggufs:
        by_size = sorted(ggufs, key=lambda p: p.stat().st_size, reverse=True)
        text_encoder = by_size[0]
        if motion_model is None and len(by_size) >= 2:
            motion_model = by_size[1]
    if motion_model is None:
        for path in safetensors:
            if not contains_banned_model_name(path.name):
                motion_model = path
                break
    return text_encoder, motion_model, errors


def inspect_ggml_bundle(folder, *, verify_hashes=False):
    """Validate a local kimodo.cpp GGML bundle directory without modifying it."""
    root = Path(folder)
    if root.is_symlink() or not root.is_dir():
        return GGMLBundle(False, str(root), errors=("missing_folder",))
    root_resolved = root.resolve()
    errors = []
    all_files, symlinks = _safe_walk_files(root, root_resolved)
    for bad in symlinks:
        errors.append("unsafe_symlink:" + bad)

    manifest_data = {}
    manifest_path = root / GGML_MANIFEST
    has_manifest = manifest_path.is_file() and _within_root(manifest_path, root_resolved)
    if has_manifest:
        try:
            manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest_data, dict):
                errors.append("bad_manifest")
                manifest_data = {}
        except (OSError, ValueError):
            errors.append("bad_manifest")
    elif verify_hashes:
        errors.append("missing_manifest")

    binary = _find_first(root, root_resolved, BINARY_NAMES)
    library = _find_first(root, root_resolved, LIBRARY_NAMES)
    if binary is None:
        errors.append("missing_runtime_binary")

    text_encoder, motion_model, model_errors = _classify_models(all_files)
    errors.extend(model_errors)
    if text_encoder is None:
        errors.append("missing_text_encoder")
    elif not is_gguf_file(text_encoder):
        errors.append("invalid_gguf_header:" + text_encoder.name)

    if motion_model is None:
        errors.append("missing_motion_model")
    elif motion_model.suffix.lower() == ".gguf" and not is_gguf_file(motion_model):
        errors.append("invalid_gguf_header:" + motion_model.name)

    tokenizer = _find_first(root, root_resolved, TOKENIZER_NAMES)
    if tokenizer is None:
        tok_low = set(TOKENIZER_NAMES)
        tokenizer = next((p for p in all_files if p.name.lower() in tok_low), None)
    if tokenizer is None:
        errors.append("missing_tokenizer")
    elif tokenizer.suffix.lower() == ".gguf" and not is_gguf_file(tokenizer):
        errors.append("invalid_gguf_header:" + tokenizer.name)

    files_spec = manifest_data.get("files") if isinstance(manifest_data.get("files"), dict) else None
    if verify_hashes and has_manifest and not files_spec:
        errors.append("bad_manifest")
    if isinstance(files_spec, dict):
        for rel, expected in files_spec.items():
            rel_path = Path(rel)
            if rel_path.is_absolute() or ".." in rel_path.parts:
                errors.append("bad_manifest_path:" + str(rel))
                continue
            target = root / rel_path
            if not target.is_file() or not _within_root(target, root_resolved):
                errors.append("missing_manifest_file:" + str(rel))
                continue
            if not isinstance(expected, dict):
                errors.append("bad_manifest_entry:" + str(rel))
                continue
            exp_size = expected.get("size")
            if isinstance(exp_size, int) and target.stat().st_size != exp_size:
                errors.append("size_mismatch:" + str(rel))
            exp_sha = expected.get("sha256")
            if verify_hashes:
                if not _is_sha256_hex(exp_sha):
                    errors.append("bad_manifest_digest:" + str(rel))
                elif sha256_file(target) != exp_sha.lower():
                    errors.append("digest_mismatch:" + str(rel))
        if verify_hashes:
            for req in (binary, text_encoder, motion_model, tokenizer):
                if req is None:
                    continue
                rel_key = req.relative_to(root).as_posix()
                if rel_key not in files_spec:
                    errors.append("manifest_missing_required:" + rel_key)

    licences = tuple(sorted(
        p.name for p in all_files if p.parent == root and (
            p.name.upper().startswith("LICENSE") or p.name.upper().startswith("NOTICE"))
    ))
    total_bytes = sum(p.stat().st_size for p in all_files)
    return GGMLBundle(
        ok=not errors,
        root=str(root),
        binary=str(binary) if binary is not None else "",
        library=str(library) if library is not None else "",
        text_encoder=str(text_encoder) if text_encoder is not None else "",
        motion_model=str(motion_model) if motion_model is not None else "",
        tokenizer=str(tokenizer) if tokenizer is not None else "",
        licences=licences,
        errors=tuple(errors),
        supports_constraints=bool(manifest_data.get("supports_constraints", False)),
        supports_multi_prompt=bool(manifest_data.get("supports_multi_prompt", False)),
        total_bytes=total_bytes,
        backend_hint=str(manifest_data.get("backend", "cpu")),
    )


def ggml_installed(base):
    """Readiness check: a verified kimodo.cpp bundle with an executable binary is installed under ``base/ggml``."""
    if base is None:
        return False
    root = ggml_root(base)
    if not root.is_dir():
        return False
    rec_path = Path(base) / GGML_INSTALL_RECORD
    if not rec_path.is_file():
        return False
    try:
        rec = json.loads(rec_path.read_text(encoding="utf-8"))
        if not isinstance(rec, dict) or rec.get("engine") != "kimodo_ggml" or not rec.get("binary"):
            return False
    except (OSError, ValueError):
        return False
    bundle = inspect_ggml_bundle(root, verify_hashes=False)
    if not bundle.ok or not bundle.binary:
        return False
    return Path(bundle.binary).is_file() and Path(bundle.binary).name == rec.get("binary")


def remove_ggml(base):
    """Remove the installed GGML bundle and its install record; returns bytes freed."""
    root = ggml_root(base)
    rec = Path(base) / GGML_INSTALL_RECORD
    freed = sum(f.stat().st_size for f in root.rglob("*") if f.is_file() and not f.is_symlink()) if root.exists() else 0
    if root.exists():
        shutil.rmtree(owned_paths.require_writable(root), ignore_errors=True)
    if rec.exists():
        try:
            owned_paths.require_writable(rec).unlink()
        except OSError:
            pass
    return freed if not root.exists() else 0
