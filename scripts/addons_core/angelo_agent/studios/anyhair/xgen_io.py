# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ogawa structural validator and atomic multi-file bundle publisher for Maya XGen exports."""

import os
import struct
import tempfile

from ...v300_path_guard import require_write_path


def verify_xgen_ogawa_structure(blob, *, expected_root_children=1, expected_nested_children=None):
    """Independently traverse Ogawa groups & child-header blocks to catch any header framing corruption."""
    if len(blob) < 16 or blob[:5] != b"Ogawa" or blob[5] != 0xFF:
        raise ValueError("Invalid Ogawa archive header")

    def _read_group(off):
        if off & (1 << 63) or off + 8 > len(blob):
            raise ValueError(f"Invalid Ogawa group offset {off}")
        cnt = struct.unpack_from("<Q", blob, off)[0]
        end = off + 8 + cnt * 8
        if end > len(blob):
            raise ValueError("Truncated Ogawa group table")
        return list(struct.unpack_from(f"<{cnt}Q", blob, off + 8))

    def _read_data(ref):
        if not (ref & (1 << 63)):
            raise ValueError("Expected Ogawa data ref")
        off = ref & ((1 << 63) - 1)
        if off + 8 > len(blob):
            raise ValueError("Truncated Ogawa data header")
        sz = struct.unpack_from("<Q", blob, off)[0]
        if off + 8 + sz > len(blob):
            raise ValueError("Truncated Ogawa data payload")
        return blob[off + 8:off + 8 + sz]

    def _parse_child_headers(raw, n_children):
        if len(raw) < 32:
            raise ValueError("Child header block shorter than 32-byte footer")
        body, pos = raw[:-32], 0
        names = []
        for _ in range(n_children):
            if pos + 4 > len(body):
                raise ValueError("Truncated child name length")
            nlen = struct.unpack_from("<I", body, pos)[0]
            pos += 4
            if nlen == 0 or nlen > 4096 or pos + nlen + 1 > len(body):
                raise ValueError(f"Corrupt child header name length {nlen}")
            names.append(body[pos:pos + nlen].decode("utf-8"))
            pos += nlen + 1
        if pos != len(body):
            raise ValueError(f"Trailing {len(body) - pos} bytes in child header block")
        return names

    root_off = struct.unpack_from("<Q", blob, 8)[0]
    root_ch = _read_group(root_off)
    if len(root_ch) < 6:
        raise ValueError("Invalid Alembic root group")
    top_ch = _read_group(root_ch[2])
    n_top_objs = len(top_ch) - 2
    if n_top_objs != expected_root_children:
        raise ValueError(f"Expected {expected_root_children} top objects, got {n_top_objs}")
    _parse_child_headers(_read_data(top_ch[-1]), n_top_objs)
    if expected_nested_children is not None:
        xf_ch = _read_group(top_ch[1])
        n_nested = len(xf_ch) - 2
        if n_nested != expected_nested_children:
            raise ValueError(f"Expected {expected_nested_children} guide transforms, got {n_nested}")
        g_names = _parse_child_headers(_read_data(xf_ch[-1]), n_nested)
        for ci in range(n_nested):
            g_ch = _read_group(xf_ch[1 + ci])
            _parse_child_headers(_read_data(g_ch[-1]), len(g_ch) - 2)
        return g_names
    return []


def xgen_bundle_paths(abc_path, *, include_scalp=True, include_script=True, enforce_path_guard=False):
    """Return validated ``(abc_path, scalp_obj_path_or_None, script_py_path_or_None)`` for an XGen target."""
    raw = str(abc_path or "").strip()
    if enforce_path_guard:
        abs_abc = str(require_write_path(raw, forbid_symlinks=True))
    else:
        abs_abc = os.path.abspath(os.path.expanduser(raw))
    stem, _ = os.path.splitext(abs_abc)
    scalp_p = f"{stem}_scalp.obj" if include_scalp else None
    script_p = f"{stem}_maya_import.py" if include_script else None
    if enforce_path_guard:
        if scalp_p:
            scalp_p = str(require_write_path(scalp_p, forbid_symlinks=True))
        if script_p:
            script_p = str(require_write_path(script_p, forbid_symlinks=True))
    return abs_abc, scalp_p, script_p


def _atomic_restore_file(dst, data, shared_replace):
    parent = os.path.dirname(os.path.abspath(dst))
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".angelo_xgrb_", dir=parent or None)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        shared_replace.replace(tmp, dst)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def atomic_publish_bundle(file_payloads):
    """Stage all bundle outputs to sibling temp files, then swap with full atomic rollback on any failure."""
    from ... import shared_replace
    staged, backups, replaced = [], {}, []
    try:
        for dst, raw in file_payloads:
            parent = os.path.dirname(os.path.abspath(dst))
            if parent:
                os.makedirs(parent, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".angelo_xg_", dir=parent or None)
            staged.append((dst, tmp))
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
        for dst, _ in staged:
            backups[dst] = shared_replace.read_bytes(dst) if os.path.isfile(dst) else None
        for dst, tmp in staged:
            shared_replace.replace(tmp, dst)
            replaced.append(dst)
    except Exception as orig_exc:
        rb_errors = []
        for dst in reversed(replaced):
            prev = backups.get(dst)
            try:
                if prev is None:
                    if os.path.exists(dst):
                        os.remove(dst)
                else:
                    _atomic_restore_file(dst, prev, shared_replace)
            except Exception as rb_exc:  # noqa: BLE001
                rb_errors.append(f"{dst}: {rb_exc}")
        if rb_errors:
            raise OSError(f"{orig_exc} (rollback errors: {'; '.join(rb_errors)})") from orig_exc
        raise
    finally:
        for _dst, tmp in staged:
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
