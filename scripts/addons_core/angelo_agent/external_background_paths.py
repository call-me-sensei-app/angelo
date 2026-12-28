# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hardened ``.blend`` path, privacy, symlink/junction, policy, and working-copy helpers for
``external_background`` (and shared with ``external_parts`` and ``worker_host``).

Standard library + pure-Python Angelo modules only; no ``bpy``.
"""

import inspect
import os
import secrets
import stat
import sys
from pathlib import Path

from . import app_policy, external_requests, hidden_copy, managed_policy, nofollow, owned_paths
from . import private_roots, shared_replace, storage
from .external_clients import AppRegistry
from .external_mcp_hidden import access_refusal

MAX_BLEND_COPY_BYTES = 2 * 1024 * 1024 * 1024   # 2 GiB safety bound for working-copy / part copies.
_DARWIN_SYSTEM_LINKS = frozenset({"/tmp", "/var", "/etc"})


# ---------------------------------------------------------------------------
# Hardened .blend path & copy helpers (shared with external_parts)
# ---------------------------------------------------------------------------

def _within(path, root):
    p = os.path.normcase(os.path.abspath(str(path)))
    r = os.path.normcase(os.path.abspath(str(root)))
    if sys.platform in ("darwin", "win32"):
        p, r = p.casefold(), r.casefold()
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


def _same_file(first, second):
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _private_root_paths(state_directory=None, environ=None):
    """Read-only lookup of private state/account/data roots (never writes ``used-private-stores.json`` or locks)."""
    roots = []
    if state_directory is not None:
        roots.append(Path(state_directory))
    try:
        conn = storage.connection_directory(environ)
        roots.append(conn)
    except (OSError, ValueError, RuntimeError):
        conn = None
    if state_directory is not None and conn is not None:
        try:
            roots.extend(private_roots._compute(state_directory, conn, (), environ))
        except (OSError, ValueError, RuntimeError):
            pass
    try:
        roots.append(storage.data_directory(environ))
    except (OSError, ValueError, RuntimeError):
        pass
    try:
        roots.extend(private_roots.registered())
    except Exception:  # noqa: BLE001
        pass
    return roots


def _accepts_kwarg(fn, name):
    """True when ``fn`` explicitly accepts keyword argument ``name`` (or ``**kwargs``), checked BEFORE calling
    so a mutating call is never retried after an internal ``TypeError``."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    param = sig.parameters.get(name)
    if param is not None and param.kind in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


def _private_root_snapshot(state_directory=None, environ=None):
    """Serializable ``(roots, families)`` snapshot for passing host private-root rules to an isolated worker."""
    roots = [os.path.abspath(str(r)) for r in _private_root_paths(state_directory, environ)]
    try:
        families = [(os.path.abspath(str(p)), str(pref)) for p, pref in private_roots.families()]
    except Exception:  # noqa: BLE001
        families = []
    return roots, families


def _is_private_path(path, *, state_directory=None, environ=None, extra_roots=(), extra_families=()):
    target = Path(os.path.abspath(str(path)))
    ancestors = [target, *target.parents]
    existing_ancestors = []
    for anc in ancestors:
        try:
            if anc.exists():
                existing_ancestors.append(anc)
        except OSError:
            pass
    candidates = [str(target)]
    try:
        candidates.append(os.path.realpath(str(target)))
    except OSError:
        pass
    roots = _private_root_paths(state_directory, environ)
    for extra in extra_roots:
        if extra:
            roots.append(Path(extra))
    for root in roots:
        root_path = Path(os.path.abspath(str(root)))
        # Primary check: filesystem (st_dev, st_ino) identity across existing ancestors (immune to macOS case folding).
        try:
            root_exists = root_path.exists()
        except OSError:
            root_exists = False
        if root_exists:
            for anc in existing_ancestors:
                if _same_file(anc, root_path):
                    return True
        root_variants = [str(root_path)]
        try:
            root_variants.append(os.path.realpath(str(root_path)))
        except OSError:
            pass
        for cand in candidates:
            for rv in root_variants:
                if _within(cand, rv):
                    return True
    try:
        families = list(private_roots.families())
    except Exception:  # noqa: BLE001
        families = []
    for extra_pair in extra_families:
        if len(extra_pair) == 2:
            families.append((Path(extra_pair[0]), str(extra_pair[1])))
    for parent, prefix in families:
        parent_path = Path(os.path.abspath(str(parent)))
        pref_fold = prefix.casefold() if sys.platform in ("darwin", "win32") else os.path.normcase(prefix)
        try:
            parent_exists = parent_path.exists()
        except OSError:
            parent_exists = False
        if parent_exists:
            for anc in ancestors:
                anc_parent = anc.parent
                try:
                    anc_parent_exists = anc_parent != anc and anc_parent.exists()
                except OSError:
                    anc_parent_exists = False
                if anc_parent_exists and _same_file(anc_parent, parent_path):
                    name_fold = anc.name.casefold() if sys.platform in ("darwin", "win32") else os.path.normcase(anc.name)
                    if name_fold.startswith(pref_fold):
                        return True
        parent_variants = [str(parent_path)]
        try:
            parent_variants.append(os.path.realpath(str(parent_path)))
        except OSError:
            pass
        for cand in candidates:
            for pv in parent_variants:
                if _within(cand, pv):
                    c_norm = os.path.normcase(os.path.abspath(cand))
                    p_norm = os.path.normcase(os.path.abspath(pv)).rstrip(os.sep)
                    if sys.platform in ("darwin", "win32"):
                        c_norm, p_norm = c_norm.casefold(), p_norm.casefold()
                    suffix = c_norm[len(p_norm):].lstrip(os.sep)
                    first = suffix.split(os.sep, 1)[0] if suffix else ""
                    if first and first not in (".", "..") and first.startswith(pref_fold):
                        return True
    return False


def check_no_link_ancestors(path, *, include_leaf=True, label="file"):
    """Reject symlinks and Windows junctions on every existing ancestor (and leaf when ``include_leaf``)."""
    path = Path(path)
    parts = path.parts
    if not parts:
        raise ValueError(f"{label} path is empty")
    limit = len(parts) if include_leaf else max(1, len(parts) - 1)
    current = Path(parts[0])
    for idx in range(1, limit):
        current = current / parts[idx]
        if (sys.platform == "darwin" and idx == 1 and str(current) in _DARWIN_SYSTEM_LINKS):
            try:
                if os.readlink(current) == "private/" + current.name:
                    continue
            except OSError:
                pass
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            break
        except OSError as error:
            raise ValueError(f"Cannot inspect {label} path: {error.strerror or error}") from None
        if nofollow.is_link(info):
            raise ValueError(f"{label} path must not contain symbolic links or junctions")


def open_verified_blend(path, *, max_bytes=MAX_BLEND_COPY_BYTES, label="file", state_directory=None, environ=None):
    """Open an existing ``.blend`` file without following symlinks, verifying regular file, non-private root,
    size cap, and Blender magic header. Returns ``(fd, fstat_result)``."""
    path = Path(path)
    check_no_link_ancestors(path, include_leaf=True, label=label)
    if _is_private_path(path, state_directory=state_directory, environ=environ):
        raise ValueError(f"{label} cannot be inside Angelo's private state folders")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = nofollow.open(path, flags)
    except OSError as error:
        raise ValueError(f"Cannot open {label}: {error.strerror or error}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{label} must be a regular .blend file")
        if max_bytes is not None and info.st_size > max_bytes:
            raise ValueError(f"{label} exceeds the maximum size limit ({max_bytes} bytes)")
        head = os.read(fd, 8)
        if not head.startswith(hidden_copy.MAGIC):
            raise ValueError(f"{label} is not a valid .blend file")
        os.lseek(fd, 0, os.SEEK_SET)
        return fd, info
    except BaseException:
        os.close(fd)
        raise


def copy_blend_exclusive(source_path, target_path, *, max_bytes=MAX_BLEND_COPY_BYTES, mode=None,
                         check_target_private=True, label="file", state_directory=None, environ=None,
                         return_identity=False):
    """Copy a verified ``.blend`` into an atomically created (``O_CREAT|O_EXCL``) destination, preserving strict
    permissions and capping total bytes copied. Raises ``FileExistsError`` if ``target_path`` already exists."""
    target_path = Path(target_path)
    check_no_link_ancestors(target_path, include_leaf=False, label="output")
    if check_target_private and _is_private_path(target_path, state_directory=state_directory, environ=environ):
        raise ValueError("Output path cannot be inside Angelo's private state folders")
    owned_paths.require_writable(target_path)
    src_fd, src_info = open_verified_blend(
        source_path, max_bytes=max_bytes, label=label, state_directory=state_directory, environ=environ,
    )
    target_mode = ((stat.S_IMODE(src_info.st_mode) & 0o666) | 0o600) if mode is None else mode
    dst_fd = None
    dst_identity = None
    try:
        dst_fd = os.open(
            target_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow.FLAG | getattr(os, "O_CLOEXEC", 0),
            target_mode,
        )
        dst_info = os.fstat(dst_fd)
        dst_identity = (dst_info.st_dev, dst_info.st_ino)
        owned_paths.own(target_path)
        if os.name != "nt":
            try:
                os.fchmod(dst_fd, target_mode)
            except OSError:
                pass
        copied = 0
        with os.fdopen(src_fd, "rb") as src_handle, os.fdopen(dst_fd, "wb") as dst_handle:
            src_fd = dst_fd = None
            while True:
                chunk = src_handle.read(1 << 20)
                if not chunk:
                    break
                copied += len(chunk)
                if max_bytes is not None and copied > max_bytes:
                    raise ValueError(f"{label} exceeds the maximum size limit ({max_bytes} bytes)")
                dst_handle.write(chunk)
            dst_handle.flush()
            os.fsync(dst_handle.fileno())
    except BaseException:
        if src_fd is not None:
            os.close(src_fd)
        if dst_fd is not None:
            os.close(dst_fd)
        if dst_identity is not None:
            try:
                cur = os.lstat(target_path)
                if (cur.st_dev, cur.st_ino) == dst_identity:
                    owned_paths.require_writable(target_path)
                    os.unlink(target_path)
            except OSError:
                pass
        raise
    if return_identity:
        return target_mode, dst_identity
    return target_mode


# ---------------------------------------------------------------------------
# Policy, approval floor & live connection stamp
# ---------------------------------------------------------------------------

def app_connection_stamp(state_directory, client):
    """Current ``(app_kind, connected_at, approval_floor, key_stat)`` of connected app ``client``, or ``None``."""
    if not state_directory or not client:
        return None
    registry = AppRegistry(state_directory)
    record = registry.load().get(client)
    if record is None or registry.key(client) is None:
        return None
    try:
        info = os.stat(registry.keys / client)
    except OSError:
        return None
    return (record.get("app"), record.get("connected_at"), record.get("approval"),
            (info.st_dev, info.st_ino, info.st_mtime_ns))


def check_policy(state_directory, client=None, environ=None, *, steering=True, action=None, expected_stamp=None):
    """Return ``(code, message)`` refusal if local CLI / org policy / approval floor / revocation forbids this
    background action, else ``None``."""
    refusal = access_refusal(environ)
    if refusal:
        return "refused", refusal
    conn_dir = storage.connection_directory(environ)
    policy = managed_policy.with_kept_organization(managed_policy.reload(), conn_dir)
    if not policy.allow_local_cli_access:
        return "refused", str(managed_policy.off_reason(policy, "allow_local_cli_access", managed_policy.CLI_OFF))
    effective_action = action or ("direct_edit" if steering else "direct_read")
    if client is not None:
        stamp = app_connection_stamp(state_directory, client)
        if stamp is None:
            return "not_connected", "This app was disconnected in Angelo: connect it in Angelo first."
        if expected_stamp is not None and (stamp[0], stamp[1], stamp[3]) != (
                expected_stamp[0], expected_stamp[1], expected_stamp[3]):
            return "unavailable", "This app was disconnected or connected again with a new key in Angelo."
        kind, _connected_at, approval, _key_stat = stamp
        why = app_policy.refusal(policy, kind, effective_action)
        if why is not None:
            return "organization_policy", str(why)
        if steering and approval in ("READ_ONLY", "ASK"):
            return "refused", (f"This app's approval mode in Angelo is {approval}; unattended background edits are "
                               "refused (open the file in Angelo's window for edits).")
    else:
        why = app_policy.refusal(policy, "other", effective_action)
        if why is not None:
            return "organization_policy", str(why)
    if steering and (policy.require_ask_for_edits or not policy.allow_auto_approval):
        field = "require_ask_for_edits" if policy.require_ask_for_edits else "allow_auto_approval"
        reason = managed_policy.off_reason(
            policy, field,
            "Organization policy requires human Ask approval for scene edits, so background mode "
            "allows read-only inspection/checks only (open the file in Angelo's window to edit).",
        )
        return "refused", str(reason)
    return None


def _projection_roots(state_directory=None, environ=None):
    roots = list(external_requests.default_roots())
    if state_directory is not None:
        roots.insert(0, (str(state_directory), "<angelo-state>"))
    try:
        roots.insert(0, (str(storage.connection_directory(environ)), "<angelo-connections>"))
    except (OSError, ValueError, RuntimeError):
        pass
    return tuple(roots)


def _project_text(text, roots):
    return external_requests.project(str(text), roots)


def _check_blend_path(raw, *, must_exist, require_absolute=False, label="file", state_directory=None, environ=None):
    if not isinstance(raw, str) or not raw.strip() or len(raw) > hidden_copy.MAX_PATH_CHARS or "\x00" in raw:
        raise ValueError(f"{label} must be a non-empty .blend file path")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        if require_absolute:
            raise ValueError(f"{label} must be an absolute .blend file path")
        path = Path.cwd() / path
    if path.suffix.lower() != ".blend":
        if path.suffix.lower() in (".fbx", ".glb", ".gltf", ".usd", ".usdc", ".usda", ".usdz",
                                   ".obj", ".abc", ".stl", ".ply", ".step", ".stp", ".iges", ".igs", ".dxf", ".3dm"):
            raise ValueError(
                f"{label} must end with .blend (open a working .blend with mode='background', "
                "then call angelo_import_file to import 3D/CAD files)"
            )
        raise ValueError(f"{label} must end with .blend")
    check_no_link_ancestors(path, include_leaf=must_exist or os.path.lexists(path), label=label)
    if _is_private_path(path, state_directory=state_directory, environ=environ):
        raise ValueError(f"{label} cannot be inside Angelo's private state folders")
    if not path.parent.is_dir():
        raise ValueError(f"Parent folder of {label} does not exist")
    if must_exist:
        fd, _info = open_verified_blend(path, label=label, state_directory=state_directory, environ=environ)
        os.close(fd)
    return path


def _working_copy_candidates(source):
    stem = source.stem
    for index in range(1, 100):
        suffix = "" if index == 1 else f" {index}"
        yield source.with_name(f"{stem} (Angelo copy{suffix}).blend")
    for _ in range(16):
        yield source.with_name(f"{stem} (Angelo copy {secrets.token_hex(4)}).blend")


def _claim_working_copy(source, *, state_directory=None, environ=None):
    """Atomically claim and copy a non-clobbering working copy beside ``source``; returns ``(path, identity)``."""
    for candidate in _working_copy_candidates(source):
        if os.path.lexists(candidate):
            continue
        try:
            _mode, identity = copy_blend_exclusive(
                source, candidate, state_directory=state_directory, environ=environ, return_identity=True,
            )
            return candidate, identity
        except FileExistsError:
            continue
    raise ValueError("Too many working copies already exist beside this file")


def prepare_target_plan(source_raw, *, output_raw=None, in_place=False, read_only=False, require_absolute=False,
                        state_directory=None, environ=None):
    """Validate source/output paths and return the exact creation/staging plan carrying ownership identity
    straight from the exclusive create (never re-stating a target that another process might have created)."""
    if output_raw and in_place:
        raise ValueError("Specify either output or in_place, not both")
    if read_only and output_raw:
        raise ValueError("output cannot be used with read-only calls")
    source_must_exist = read_only
    source = _check_blend_path(
        source_raw, must_exist=source_must_exist, require_absolute=require_absolute,
        label="file", state_directory=state_directory, environ=environ,
    )
    if read_only:
        return {"source": source, "target": source, "created": False, "stage_blank": False, "created_identity": None}
    if in_place:
        if os.path.lexists(source):
            fd, _info = open_verified_blend(source, label="file", state_directory=state_directory, environ=environ)
            os.close(fd)
        return {"source": source, "target": source, "created": False, "stage_blank": False, "created_identity": None}
    if output_raw:
        target = _check_blend_path(
            output_raw, must_exist=False, require_absolute=require_absolute,
            label="output", state_directory=state_directory, environ=environ,
        )
        if os.path.lexists(target):
            raise ValueError(f"output file already exists ({target.name}); choose a new path or pass in_place=true")
        if os.path.lexists(source):
            try:
                _mode, identity = copy_blend_exclusive(
                    source, target, state_directory=state_directory, environ=environ, return_identity=True,
                )
            except FileExistsError:
                raise ValueError(f"output file already exists ({target.name}); choose a new path") from None
            return {"source": source, "target": target, "created": True, "stage_blank": False,
                    "created_identity": identity}
        return {"source": source, "target": target, "created": True, "stage_blank": True, "created_identity": None}
    if not os.path.lexists(source):
        # Lazy create-if-missing: stage privately and publish exclusively to source (never clobbers a concurrent file).
        return {"source": source, "target": source, "created": True, "stage_blank": True, "created_identity": None}
    # Safe default for existing files: atomically claimed working copy next to source (source is never overwritten).
    target, identity = _claim_working_copy(source, state_directory=state_directory, environ=environ)
    return {"source": source, "target": target, "created": True, "stage_blank": False, "created_identity": identity}


def prepare_target(source_raw, *, output_raw=None, in_place=False, read_only=False, require_absolute=False,
                   state_directory=None, environ=None):
    """Validate source/output paths and return ``(source_path, target_path, created_by_us)``."""
    plan = prepare_target_plan(
        source_raw, output_raw=output_raw, in_place=in_place, read_only=read_only,
        require_absolute=require_absolute, state_directory=state_directory, environ=environ,
    )
    return plan["source"], plan["target"], plan["created"]


def _verify_owned_target(path, identity):
    """Fail closed if ``path`` was replaced by a symlink or foreign inode before opening."""
    if identity is None:
        return
    try:
        cur = os.lstat(path)
    except OSError as error:
        raise ValueError(f"Prepared output file is no longer accessible: {error.strerror or error}") from None
    if nofollow.is_link(cur) or not stat.S_ISREG(cur.st_mode) or (cur.st_dev, cur.st_ino) != identity:
        raise ValueError("Prepared output file changed before opening; refusing to open a foreign file")


def remove_if_owned(path, identity):
    """Remove ``path`` via ``shared_replace.remove`` ONLY when its live ``(st_dev, st_ino)`` matches ``identity``."""
    if path is None or identity is None:
        return
    try:
        cur = os.lstat(path)
        if (cur.st_dev, cur.st_ino) == identity:
            shared_replace.remove(path, told=False)
    except OSError:
        pass
