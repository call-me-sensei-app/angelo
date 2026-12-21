# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Content-hashed build dependency graph & deterministic single-frame cache (NO_NUMPY_OK).

Tracks explicit node inputs (``files``, ``settings``, ``needs``) and ``products``,
flags exact affected vs. unchanged nodes with the ``first_changed_input`` chain,
and provides a pickle-free content-addressed ``FrameCache`` for deterministic outputs.
"""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

GRAPH_FORMAT = 1
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_NAME_RE = re.compile(r"^[a-z0-9_]+$")


def canonical_digest(value):
    """Return SHA-256 hex digest of a canonical JSON value (rejects NaN/Inf)."""
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def content_digest(*items):
    """Return length-framed SHA-256 hex digest over JSON values and numeric NumPy arrays."""
    key = hashlib.sha256()

    def _update(data):
        key.update(len(data).to_bytes(8, "big"))
        key.update(data)

    for item in items:
        if hasattr(item, "dtype") and hasattr(item, "shape") and hasattr(item, "tobytes"):
            import numpy as np

            arr = np.asarray(item)
            if arr.dtype.kind not in "bifu":
                raise TypeError("FrameCache/content_digest only accepts numeric arrays")
            c_arr = np.ascontiguousarray(arr)
            _update(b"array")
            _update(c_arr.dtype.str.encode("ascii"))
            _update(json.dumps(list(c_arr.shape)).encode("ascii"))
            _update(memoryview(c_arr).cast("B") if c_arr.size else b"")
        else:
            _update(b"json")
            raw = json.dumps(item, allow_nan=False, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            _update(raw.encode("utf-8"))
    return key.hexdigest()


def sha256_file_checked(path):
    """Stream-hash a file while verifying its stat identity does not change mid-read."""
    p = Path(path)
    h = hashlib.sha256()
    with p.open("rb") as fp:
        before = os.fstat(fp.fileno())
        for block in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(block)
        after = p.stat()
    stamp = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    if stamp(before) != stamp(after):
        raise ValueError(f"Artifact changed during read: {p.name}")
    return h.hexdigest()


def snapshot_build_graph(root, recipe, *, strict=True):
    """Evaluate a build recipe into a signed content-hashed receipt.

    Recipe schema::

        {"format": 1, "nodes": {
            "<node>": {
                "files": ["rel/input.png"],
                "settings": {...},
                "needs": ["upstream_node"],
                "products": ["rel/out.glb"],
            }
        }}
    """
    root_path = Path(root).resolve(strict=True)
    if not isinstance(recipe, dict) or recipe.get("format") != GRAPH_FORMAT or set(recipe) != {"format", "nodes"}:
        raise ValueError("Unknown build graph recipe")
    nodes = recipe["nodes"]
    if not isinstance(nodes, dict) or not nodes:
        raise ValueError("Empty build graph")

    out = {}
    active = set()
    files = {}
    owners = {}

    def _resolve(rel_name):
        if not isinstance(rel_name, str) or not rel_name:
            raise ValueError("Expected non-empty relative path")
        p = Path(rel_name)
        dest = (root_path / p).resolve()
        if p.is_absolute() or ".." in p.parts or not dest.is_relative_to(root_path):
            raise ValueError(f"Expected a path under the recipe root: {rel_name}")
        if dest not in files:
            if not dest.is_file() and not strict:
                files[dest] = None
            elif not dest.is_file():
                raise FileNotFoundError(f"Missing declared artifact: {rel_name}")
            else:
                files[dest] = sha256_file_checked(dest)
        return files[dest]

    def _evaluate(node_name):
        if node_name in out:
            return out[node_name]["key"]
        if node_name not in nodes or node_name in active:
            raise ValueError(f"Unknown input or cycle at {node_name}")
        active.add(node_name)
        spec = nodes[node_name]
        if not isinstance(spec, dict) or set(spec) - {"files", "settings", "needs", "products"}:
            raise ValueError(f"Unknown fields for {node_name}")
        paths = spec.get("files", [])
        results = spec.get("products", [])
        needs = spec.get("needs", [])
        if any(not isinstance(v, list) or len(v) != len(set(v)) for v in (paths, results, needs)):
            raise ValueError(f"Each named input must occur once per role in {node_name}")
        if not paths and "settings" not in spec and not needs:
            raise ValueError(f"No declared input for {node_name}")
        parents = {p: _evaluate(p) for p in sorted(needs)}
        sources = {p: _resolve(p) for p in sorted(paths)}
        outputs = {p: _resolve(p) for p in sorted(results)}
        for p in outputs:
            dest = (root_path / p).resolve()
            if dest in owners:
                raise ValueError(f"Shared output between {node_name} and {owners[dest]}")
            owners[dest] = node_name
        raw_settings = spec.get("settings", {})
        setting_keys = (
            {str(sk): canonical_digest(sv) for sk, sv in sorted(raw_settings.items())}
            if isinstance(raw_settings, dict) else {}
        )
        entry = {
            "files": sources,
            "settings": canonical_digest(raw_settings),
            "setting_keys": setting_keys,
            "products": outputs,
            "needs": parents,
        }
        entry["key"] = canonical_digest(entry)
        out[node_name] = entry
        active.remove(node_name)
        return entry["key"]

    for node_name in sorted(nodes):
        _evaluate(node_name)
    for node_name, entry in out.items():
        for p in entry["files"]:
            if (root_path / p).resolve() in owners:
                raise ValueError(f"Use the producing node as a dependency: {p}")
    return {"format": GRAPH_FORMAT, "nodes": out, "signature": canonical_digest(out)}


def diff_build_graphs(old_receipt, new_receipt):
    """Compare two build receipts and report affected, unchanged, removed, and root causes."""
    def _verify(r):
        if not isinstance(r, dict) or r.get("format") != GRAPH_FORMAT:
            raise ValueError("Invalid build receipt")
        if r.get("signature") != canonical_digest(r.get("nodes")):
            raise ValueError("Invalid build receipt signature")
        return r["nodes"]

    old_nodes, new_nodes = _verify(old_receipt), _verify(new_receipt)
    details = {}
    busy = set()

    def _explain(k):
        if k in details:
            return details[k]
        if k in busy:
            raise ValueError(f"Cyclic build receipt at {k}")
        busy.add(k)
        row = new_nodes[k]
        base = old_nodes.get(k, {})
        reasons = []
        direct_first = None

        def _add_direct(msg):
            nonlocal direct_first
            reasons.append(msg)
            if direct_first is None:
                direct_first = f"{k}: {msg}"

        if k not in old_nodes:
            _add_direct("New step")
        for area, label in (("files", "Input"), ("products", "Output")):
            prior = base.get(area, {})
            for key in sorted(set(prior) | set(row[area])):
                if key not in row[area]:
                    _add_direct(f"{label} removed: {key}")
                elif row[area][key] is None:
                    _add_direct(f"{label} missing: {key}")
                elif row[area][key] != prior.get(key):
                    _add_direct(f"{label} changed: {key}")
        if row["settings"] != base.get("settings"):
            new_s, old_s = row.get("setting_keys"), base.get("setting_keys")
            if isinstance(new_s, dict) and isinstance(old_s, dict) and (new_s or old_s):
                diff_keys = [sk for sk in sorted(set(new_s) | set(old_s)) if new_s.get(sk) != old_s.get(sk)]
                _add_direct(f"Setting changed: {diff_keys[0]}" if diff_keys else "Settings changed")
            else:
                _add_direct("Settings changed")
        if set(row["needs"]) != set(base.get("needs", {})):
            _add_direct("Dependencies changed")

        upstream_first = None
        for p in sorted(row["needs"]):
            parent_info = _explain(p)
            if parent_info["why"]:
                reasons.append(f"{p} -> {parent_info['why'][0]}")
                if upstream_first is None:
                    upstream_first = parent_info["first_changed_input"]
        if not reasons and row["key"] != base.get("key"):
            _add_direct("Step digest changed")

        first_changed = direct_first if direct_first is not None else upstream_first
        details[k] = {
            "review": bool(reasons),
            "why": reasons,
            "first_changed_input": first_changed,
        }
        busy.remove(k)
        return details[k]

    for k in sorted(new_nodes):
        _explain(k)
    return {
        "affected": [k for k in sorted(details) if details[k]["review"]],
        "unchanged": [k for k in sorted(details) if not details[k]["review"]],
        "removed": sorted(set(old_nodes) - set(new_nodes)),
        "details": details,
    }


def build_character_stage_recipe(stages):
    """Build a canonical format-1 recipe from named character pipeline stages.

    ``stages`` maps stage names to dicts with optional ``files``, ``settings``,
    ``needs``, and ``products``. Keeps independent tracks (e.g. texture atlas vs.
    garment pattern/cloth drape vs. face expressions vs. rig/body) cleanly decoupled.
    """
    nodes = {}
    for name, spec in sorted((stages or {}).items()):
        node = {}
        if spec.get("files"):
            node["files"] = list(spec["files"])
        if "settings" in spec:
            node["settings"] = spec["settings"]
        if spec.get("needs"):
            node["needs"] = list(spec["needs"])
        if spec.get("products"):
            node["products"] = list(spec["products"])
        nodes[str(name)] = node
    return {"format": GRAPH_FORMAT, "nodes": nodes}


class FrameCache:
    """Content-addressed, pickle-free read-through cache for deterministic numeric frame data."""

    def __init__(self, directory, revision):
        self.directory = Path(directory).resolve()
        self.version = content_digest(revision)
        self.hits = 0
        self.misses = 0

    def _validate_id(self, key, name):
        if not _HEX64_RE.fullmatch(str(key or "")) or not _NAME_RE.fullmatch(str(name or "")):
            raise ValueError("Unknown content id")

    def _read_verified(self, file_path, marker, shape, dtype):
        import numpy as np
        with file_path.open("rb") as stream, np.load(stream, allow_pickle=False) as entry:
            data = entry["value"]
            if tuple(data.shape) != tuple(shape) or data.dtype != np.dtype(dtype):
                raise ValueError("Cached sample layout differs")
            sig = entry["signature"].item() if hasattr(entry["signature"], "item") else str(entry["signature"])
            if str(sig) != content_digest(marker, data):
                raise ValueError("Cached sample contents changed")
            return data

    def get(self, key, name, shape, dtype):
        self._validate_id(key, name)
        marker = content_digest(self.version, key, name)
        file_path = self.directory / marker[:2] / f"{marker}.npz"
        try:
            data = self._read_verified(file_path, marker, shape, dtype)
        except FileNotFoundError:
            self.misses += 1
            return None
        self.hits += 1
        return data

    def put(self, key, name, value):
        import numpy as np

        self._validate_id(key, name)
        arr = np.asarray(value)
        if arr.dtype.kind not in "bifu":
            raise TypeError("FrameCache only stores numeric arrays")
        marker = content_digest(self.version, key, name)
        file_path = self.directory / marker[:2] / f"{marker}.npz"
        file_path.parent.mkdir(parents=True, exist_ok=True)
        h = content_digest(marker, arr)
        with tempfile.NamedTemporaryFile(dir=file_path.parent, delete=False) as fp:
            tmp = Path(fp.name)
            try:
                np.savez_compressed(fp, signature=np.array(h), value=arr)
                fp.flush()
                os.fsync(fp.fileno())
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
        try:
            for _attempt in range(2):
                try:
                    os.link(tmp, file_path)
                    break
                except FileExistsError:
                    try:
                        other = self._read_verified(file_path, marker, arr.shape, arr.dtype)
                    except FileNotFoundError:
                        continue
                    if content_digest(marker, other) != h:
                        raise ValueError("Competing frame results differ")
                    break
        finally:
            tmp.unlink(missing_ok=True)
        return arr
