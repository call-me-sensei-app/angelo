# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The seal check's headless probe, run inside the app being checked (``release_launch_checks.seal_check``).

``Angelo --background --python release_seal_probe.py``: enables the add-on as a window launch does, then starts
the children that could write bytecode inside the app, then checks the build's precompiled bytecode, and prints
``ANGELO_SEAL_PROBE <json>``. The children:

* one started as Blender's extension system starts one (``sys.executable`` with ``bpy.app.python_args``);
* ``pip install`` of a source distribution, started the same way: pip's isolated build environment puts its own
  ``sitecustomize`` first, which hides the bundled one (offline: an in-tree backend, no requirements);
* one with ``-W``, which imports ``warnings`` before ``site``;
* a ``multiprocessing`` worker (``spawn``), as Blender's remote asset downloads start one;
* optimizing children started without ``bpy.app.python_args`` (as an add-on or a tool starts one): ``-O`` and
  ``-OO`` (the modules imported before ``sitecustomize`` read ``opt-1``/``opt-2`` bytecode, which the app does not
  ship), and ``pip install`` of the source distribution with ``PYTHONOPTIMIZE=1`` (its isolated build bypasses
  ``sitecustomize`` while optimizing). Each inherits the bytecode folder Angelo's process exported
  (``PYTHONPYCACHEPREFIX``) before its interpreter starts, so it writes there, never beside a source;
* a ``-O`` child whose environment is replaced (``env={...}``, a common pattern in add-ons and tools): it sees no
  exported folder, so the startup modules' shipped ``opt-1`` bytecode (``precompile_optimized``) is what keeps it
  from writing beside their sources.

The bytecode check: every ``.py`` that compiles in the bundled library and the scripts is satisfied by a valid
checked hash-based (PEP 552 ``0b11``) ``.pyc`` matching its source — either loose in ``__pycache__`` or packed in
``<version>/.angelo_bytecode.pak`` (``build_files/utils/angelo_python_bytecode.py`` / ``prune_app_bundle.py``). Not
the add-on's module: Blender only, standard library otherwise.
"""

import importlib.util
import json
import multiprocessing
import os
import platform
import struct
import subprocess
import sys
import sysconfig
import tempfile
import zlib

BACKEND = '''
import base64, hashlib, os, zipfile
NAME = "angelo_probe_pkg"
FILES = {NAME + "/__init__.py": b"VALUE = 1\\n",
         NAME + "-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\\nName: angelo-probe-pkg\\nVersion: 0.1\\n",
         NAME + "-0.1.dist-info/WHEEL": (b"Wheel-Version: 1.0\\nGenerator: probe\\nRoot-Is-Purelib: true\\n"
                                         b"Tag: py3-none-any\\n")}
def get_requires_for_build_wheel(config_settings=None):
    return []
def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    wheel_name, record = NAME + "-0.1-py3-none-any.whl", []
    with zipfile.ZipFile(os.path.join(wheel_directory, wheel_name), "w") as wheel:
        for path, data in FILES.items():
            wheel.writestr(path, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            record.append("%s,sha256=%s,%d" % (path, digest, len(data)))
        wheel.writestr(NAME + "-0.1.dist-info/RECORD", "\\n".join(record + [NAME + "-0.1.dist-info/RECORD,,"]) + "\\n")
    return wheel_name
'''
PYPROJECT = ('[build-system]\nrequires = []\nbuild-backend = "backend"\nbackend-path = ["."]\n\n'
             '[project]\nname = "angelo-probe-pkg"\nversion = "0.1"\n')


def run(argv, cwd, env=None):
    child = subprocess.run(argv, capture_output=True, text=True, timeout=600, cwd=cwd, env=env)
    return {"exit": child.returncode, "stdout": child.stdout.strip()[-200:], "error": child.stderr.strip()[-400:]}


_PAK_MAGIC = b"ANGBC01\x00"
_PAK_HEADER_SIZE = 24
_CHECKED_HASH = 0b11


def _pak_key(rel):
    if "\\" in rel:
        rel = rel.replace("\\", "/")
    return rel.lower() if sys.platform == "win32" else rel


def _find_pak(real_root):
    """Locate `<version>/.angelo_bytecode.pak` at or above ``real_root``."""
    folder = real_root
    for _ in range(5):
        candidate = os.path.join(folder, ".angelo_bytecode.pak")
        if os.path.lexists(candidate):
            return folder, candidate
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return None, None


class _BytecodePak:
    """Reader and structural validator for `<version>/.angelo_bytecode.pak` (ANGBC01)."""

    def __init__(self, pak_root, pak_path, expected_tag):
        self.root = pak_root
        self.path = pak_path
        self.error = None
        self._fh = None
        self._chunks = []
        self._entries = {}
        self._chunk_cache = {}
        self._chunk_errors = {}
        try:
            self._load(expected_tag)
        except Exception as exc:
            self.close()
            self.error = "%s: %s" % (os.path.basename(pak_path), exc)

    def close(self):
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None

    def _load(self, expected_tag):
        if not os.path.isfile(self.path):
            raise ValueError("not a regular file")
        size = os.path.getsize(self.path)
        if size < _PAK_HEADER_SIZE:
            raise ValueError("truncated header (%d bytes)" % size)
        fh = open(self.path, "rb")
        self._fh = fh
        header = fh.read(_PAK_HEADER_SIZE)
        if len(header) != _PAK_HEADER_SIZE:
            raise ValueError("truncated header (%d bytes)" % len(header))
        magic = header[:8]
        if magic != _PAK_MAGIC:
            if magic[:5] == b"ANGBC":
                raise ValueError("unsupported pak format version %r" % (magic,))
            raise ValueError("invalid pak magic %r" % (magic,))
        index_offset, index_comp_len, chunk_count = struct.unpack("<QII", header[8:24])
        if index_offset < _PAK_HEADER_SIZE or index_comp_len == 0 or index_offset + index_comp_len > size:
            raise ValueError("invalid index bounds (offset=%d, len=%d, size=%d)"
                             % (index_offset, index_comp_len, size))
        fh.seek(index_offset)
        index_comp = fh.read(index_comp_len)
        if len(index_comp) != index_comp_len:
            raise ValueError("truncated compressed index")
        try:
            index_raw = zlib.decompress(index_comp)
        except zlib.error as exc:
            raise ValueError("corrupt compressed index: %s" % exc) from None
        n = len(index_raw)
        pos = 0
        if pos + 2 > n:
            raise ValueError("truncated index cache_tag length")
        (tag_len,) = struct.unpack_from("<H", index_raw, pos)
        pos += 2
        if pos + tag_len + 4 > n:
            raise ValueError("truncated index header")
        try:
            pak_tag = index_raw[pos:pos + tag_len].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("invalid index cache_tag utf-8: %s" % exc) from None
        pos += tag_len
        if pak_tag != expected_tag:
            raise ValueError("cache_tag mismatch (pak=%r, runtime=%r)" % (pak_tag, expected_tag))
        (idx_chunks,) = struct.unpack_from("<I", index_raw, pos)
        pos += 4
        if idx_chunks != chunk_count:
            raise ValueError("chunk_count mismatch (header=%d, index=%d)" % (chunk_count, idx_chunks))
        if pos + chunk_count * 13 + 4 > n:
            raise ValueError("truncated chunk table")
        chunks = []
        for cid in range(chunk_count):
            c_off, c_len, codec = struct.unpack_from("<QIB", index_raw, pos)
            pos += 13
            if codec not in (0, 1, 2):
                raise ValueError("chunk %d has unsupported codec %d" % (cid, codec))
            if c_off < _PAK_HEADER_SIZE or c_off + c_len > size:
                raise ValueError("chunk %d out of bounds (offset=%d, len=%d, size=%d)"
                                 % (cid, c_off, c_len, size))
            chunks.append((c_off, c_len, codec))
        (entry_count,) = struct.unpack_from("<I", index_raw, pos)
        pos += 4
        if entry_count * 12 > n - pos:
            raise ValueError("truncated entry table")
        entries = {}
        for idx in range(entry_count):
            if pos + 2 > n:
                raise ValueError("truncated entry %d length" % idx)
            (plen,) = struct.unpack_from("<H", index_raw, pos)
            pos += 2
            if pos + plen + 10 > n:
                raise ValueError("truncated entry %d metadata" % idx)
            try:
                rel = index_raw[pos:pos + plen].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("invalid entry %d path utf-8: %s" % (idx, exc)) from None
            pos += plen
            cid, off, length = struct.unpack_from("<HII", index_raw, pos)
            pos += 10
            if cid >= chunk_count:
                raise ValueError("entry %r references invalid chunk %d" % (rel, cid))
            entries[_pak_key(rel)] = (cid, off, length)
        if pos != n:
            raise ValueError("unexpected trailing data in index (%d bytes)" % (n - pos))
        self._chunks = chunks
        self._entries = entries

    def read_entry(self, rel_key):
        """Return ``(memoryview_or_None, error_or_None)`` for ``rel_key`` (``(None, None)`` if absent)."""
        entry = self._entries.get(rel_key)
        if entry is None:
            return None, None
        cid, off, length = entry
        if cid in self._chunk_errors:
            return None, self._chunk_errors[cid]
        chunk = self._chunk_cache.get(cid)
        if chunk is None:
            c_off, c_len, codec = self._chunks[cid]
            try:
                self._fh.seek(c_off)
                raw = self._fh.read(c_len)
                if len(raw) != c_len:
                    raise ValueError("truncated chunk %d (%d/%d bytes)" % (cid, len(raw), c_len))
                if codec == 0:
                    chunk = raw
                elif codec == 1:
                    chunk = zlib.decompress(raw)
                elif codec == 2:
                    import lzma
                    chunk = lzma.decompress(raw)
                else:
                    raise ValueError("unsupported codec %d" % codec)
            except Exception as exc:
                err = "%s: chunk %d decompression failed: %s" % (os.path.basename(self.path), cid, exc)
                self._chunk_errors[cid] = err
                return None, err
            self._chunk_cache[cid] = chunk
        if off + length > len(chunk):
            return None, "%s: entry %r out of bounds in chunk %d" % (os.path.basename(self.path), rel_key, cid)
        return memoryview(chunk)[off:off + length], None


def bytecode(roots):
    """Every compilable .py must be satisfied by checked-hash (PEP 552 0b11) bytecode matching its source,
    either loose in ``__pycache__`` or packed in ``<version>/.angelo_bytecode.pak``."""
    cache_tag = sys.implementation.cache_tag
    magic = importlib.util.MAGIC_NUMBER
    report = {
        "files": 0,
        "pak_files": 0,
        "stale": [],
        "unchecked": [],
        "missing": [],
        "pak_errors": [],
        "uncompilable": 0,
    }
    pak_errors_seen = set()

    def record_pak_error(message):
        if message not in pak_errors_seen:
            pak_errors_seen.add(message)
            report["pak_errors"].append(message)

    def inspect_header(header, data, digest_box):
        if len(header) < 16 or header[:4] != magic:
            return "invalid"
        flags = int.from_bytes(header[4:8], "little")
        if flags != _CHECKED_HASH:
            return "unchecked"
        if digest_box[0] is None:
            digest_box[0] = importlib.util.source_hash(data)
        return "ok" if header[8:16] == digest_box[0] else "stale"

    paks = {}
    try:
        for root in roots:
            norm_root = os.path.normpath(root)
            real_root = os.path.realpath(norm_root)
            pak_root, pak_path = _find_pak(real_root)
            pak = None
            root_prefix = None
            if pak_path is not None:
                real_pak = os.path.realpath(pak_path)
                pak = paks.get(real_pak)
                if pak is None:
                    pak = _BytecodePak(pak_root, pak_path, cache_tag)
                    paks[real_pak] = pak
                    if pak.error is not None:
                        record_pak_error(pak.error)
                root_prefix = os.path.relpath(real_root, pak_root)

            rel_base = os.path.dirname(norm_root)
            for folder, dirs, names in os.walk(norm_root):
                dirs[:] = [name for name in dirs if name != "__pycache__"]
                for name in names:
                    if not name.endswith(".py"):
                        continue
                    source = os.path.join(folder, name)
                    cfile = os.path.join(folder, "__pycache__", "%s.%s.pyc" % (name[:-3], cache_tag))
                    with open(source, "rb") as handle:
                        data = handle.read()
                    relative = os.path.relpath(source, rel_base)
                    digest_box = [None]

                    try:
                        with open(cfile, "rb") as handle:
                            loose_header = handle.read(16)
                    except OSError:
                        loose_header = None
                    loose_status = inspect_header(loose_header, data, digest_box) if loose_header is not None else None

                    pak_status = None
                    if pak is not None and pak.error is None:
                        sub_rel = os.path.relpath(source, norm_root)
                        pak_rel = _pak_key(sub_rel if root_prefix == "." else os.path.join(root_prefix, sub_rel))
                        pak_data, pak_err = pak.read_entry(pak_rel)
                        if pak_err is not None:
                            record_pak_error(pak_err)
                            pak_status = "error"
                        elif pak_data is not None:
                            pak_status = inspect_header(pak_data, data, digest_box)
                            if pak_status == "invalid":
                                record_pak_error("%s: entry %r has invalid bytecode header"
                                                 % (os.path.basename(pak.path), pak_rel))
                                pak_status = "error"

                    has_checked = loose_status in ("ok", "stale") or pak_status in ("ok", "stale")
                    if has_checked:
                        report["files"] += 1
                        if pak_status in ("ok", "stale"):
                            report["pak_files"] += 1
                        if loose_status in ("stale", "invalid") or pak_status == "stale":
                            report["stale"].append(relative)
                        if loose_status == "unchecked" or pak_status == "unchecked":
                            report["unchecked"].append(relative)
                        continue

                    if loose_status == "unchecked" or pak_status == "unchecked":
                        report["unchecked"].append(relative)
                        continue

                    if pak_status == "error":
                        continue

                    try:
                        compile(data, source, "exec", dont_inherit=True)
                    except (SyntaxError, ValueError):
                        report["uncompilable"] += 1  # Cannot be imported either, so never compiled at run time.
                    else:
                        report["missing"].append(relative)
    finally:
        for pak in paks.values():
            pak.close()

    report["stale"] = report["stale"][:20]
    report["unchecked"] = report["unchecked"][:20]
    report["missing"] = report["missing"][:20]
    report["pak_errors"] = report["pak_errors"][:20]
    return report


def probe():
    import addon_utils
    import bpy
    result = {"pycache_prefix": sys.pycache_prefix, "writes_bytecode": not sys.flags.dont_write_bytecode,
              "python_args": list(bpy.app.python_args)}
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    result["addon"] = bool(addon_utils.check("angelo_agent")[1])
    work = tempfile.mkdtemp(prefix="angelo-seal-probe-")
    angelo_child = [sys.executable, *bpy.app.python_args]
    child = run(angelo_child + ["-c", "import sys, json, email.mime.text, urllib.request; print(sys.pycache_prefix)"],
                work)
    child["pycache_prefix"] = child.pop("stdout")
    result["python_args_child"] = child
    package = os.path.join(work, "package")
    os.makedirs(package)
    with open(os.path.join(package, "backend.py"), "w", encoding="utf-8") as handle:
        handle.write(BACKEND)
    with open(os.path.join(package, "pyproject.toml"), "w", encoding="utf-8") as handle:
        handle.write(PYPROJECT)
    result["pip_sdist_child"] = run(angelo_child + ["-m", "pip", "install", "--no-index", "--no-deps",
                                                    "--no-cache-dir", "--disable-pip-version-check",
                                                    "--target", os.path.join(work, "target"), package], work)
    result["warnings_child"] = run([sys.executable, "-W", "ignore", "-c", "import json, email.mime.text"], work)
    # Started with this process's environment only: the exported folder is all that keeps them out of the app.
    report = "import sys, json, email.mime.text, urllib.request; print(sys.pycache_prefix)"
    optimizing = {"-O": run([sys.executable, "-O", "-c", report], work),
                  "-OO": run([sys.executable, "-OO", "-c", report], work)}
    for child in optimizing.values():
        child["pycache_prefix"] = child.pop("stdout")
    optimizing["PYTHONOPTIMIZE=1 pip"] = run([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps",
                                              "--no-cache-dir", "--disable-pip-version-check",
                                              "--target", os.path.join(work, "target-optimized"), package],
                                             work, dict(os.environ, PYTHONOPTIMIZE="1"))
    # Only what the platform needs to start a process; nothing of Angelo's or Python's.
    replaced = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "SystemRoot", "TMPDIR", "TEMP", "TMP")
                if key in os.environ}
    optimizing["-O, replaced environment"] = run([sys.executable, "-O", "-c", report], work, replaced)
    result["optimize_children"] = optimizing
    with multiprocessing.get_context("spawn").Pool(1) as pool:
        # Where the worker would keep a module's bytecode: below the same folder, never next to the source.
        result["multiprocessing_child"] = {"platform": pool.apply(platform.platform),
                                           "bytecode_for": pool.apply(importlib.util.cache_from_source,
                                                                      ("/angelo-probe/module.py",))}
    python = os.path.dirname(os.path.dirname(os.path.realpath(sys.executable)))
    result["bytecode"] = bytecode([sysconfig.get_path("stdlib"), os.path.join(os.path.dirname(python), "scripts")])
    print("ANGELO_SEAL_PROBE " + json.dumps(result), flush=True)


# A spawned worker runs this file again as __mp_main__ (it has a __file__): only the launch itself probes.
if __name__ == "__main__":
    probe()
