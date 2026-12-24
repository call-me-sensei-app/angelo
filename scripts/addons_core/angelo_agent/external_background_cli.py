# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staging, exclusive publishing, and standalone ``angelo --file`` CLI runner for ``external_background``.

Standard library + pure-Python Angelo modules only; no ``bpy``.
"""

import os
import secrets
import stat
from pathlib import Path

from . import external_cli_protocol as protocol, external_clients, external_requests
from . import nofollow, owned_paths, shared_replace
from .external_background_paths import (
    _check_blend_path,
    _project_text,
    _projection_roots,
    _working_copy_candidates,
    check_no_link_ancestors,
    copy_blend_exclusive,
    open_verified_blend,
    remove_if_owned,
)
from .routing import TOOLSET_VERSION

MAX_BATCH_CALLS = 32


class _PublishDeniedError(RuntimeError):
    """Raised inside ``_publish_staged``'s ``verify`` callback when app authorization is revoked before publish."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


_B36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def _rand_b36(length):
    return "".join(secrets.choice(_B36) for _ in range(length))


def _stage_file_candidates(directory):
    """Short unique hidden staging filenames inside ``directory`` (never embeds the output stem, so valid
    paths near Windows' 259-character ``MAX_PATH`` limit still stage cleanly with Blender's ``@`` suffix)."""
    base_len = len(os.fspath(directory)) + 1
    avail = 258 - base_len   # Leave 1 char for Blender's `<path>@` save file.
    hex_bytes = 4 if avail >= 15 else (2 if avail >= 11 else 1)
    for _ in range(64):
        yield Path(directory) / f".{secrets.token_hex(hex_bytes)}.blend"


def _stage_dir_candidates(directory):
    """Short unique hidden staging directory names inside ``directory`` for atomic blank-scene reservation
    (``mkdir(exist_ok=False)`` -> ``<dir>/a.blend``, leaving room for ``a.blend@`` under Windows MAX_PATH).

    Supports output folders up to 247 characters under Windows' 259-character save limit (``.<1>/a.blend@`` = 11 chars).
    """
    base_len = len(os.fspath(directory)) + 1
    avail = 259 - base_len - 9   # `/` + `a.blend@` = 9 chars.
    for _ in range(64):
        if avail >= 10:
            name = f".a{secrets.token_hex(4)}"
        elif avail >= 6:
            name = f".a{secrets.token_hex(2)}"
        elif avail >= 3:
            name = f".{_rand_b36(2)}"
        else:
            name = f".{_rand_b36(1)}"
        yield Path(directory) / name


def _reserve_stage_dir(directory):
    """Atomically reserve an owner-only (``0o700``) hidden staging directory via ``mkdir(exist_ok=False)``.
    Returns ``(stage_dir, stage_dir / 'a.blend', dir_identity)`` so concurrent blank jobs never collide
    and cleanup is strictly bound to the directory inode we actually reserved."""
    for candidate_dir in _stage_dir_candidates(directory):
        try:
            owned_paths.require_writable(candidate_dir).mkdir(mode=0o700, exist_ok=False)
        except FileExistsError:
            continue
        owned_paths.own(candidate_dir)
        try:
            external_clients._make_private(owned_paths.require_writable(candidate_dir))
        except OSError:
            pass
        info = os.lstat(candidate_dir)
        return candidate_dir, candidate_dir / "a.blend", (info.st_dev, info.st_ino)
    raise ValueError("Could not reserve a temporary staging folder in the output directory")


def _cleanup_stage(stage_file, stage_dir, *, dir_identity=None, stage_identity=None):
    """Remove an un-published staged file and any reserved staging directory, strictly verifying ownership
    identity first (non-recursive ``rmdir``; never recursively deletes a replaced foreign directory)."""
    if stage_dir is not None:
        if dir_identity is None:
            return

        def _verify_dir():
            cur = os.lstat(stage_dir)
            if nofollow.is_link(cur) or not stat.S_ISDIR(cur.st_mode) or (cur.st_dev, cur.st_ino) != dir_identity:
                raise PermissionError("Staging directory identity changed; refusing cleanup")

        try:
            _verify_dir()
        except OSError:
            return
        targets = []
        if stage_file is not None:
            targets.append(stage_file)
            targets.append(Path(f"{stage_file}@"))
        for candidate in targets:
            try:
                shared_replace.remove(candidate, told=False, verify=_verify_dir)
            except OSError:
                pass
        try:
            _verify_dir()
            owned_paths.require_writable(stage_dir).rmdir()
        except OSError:
            pass
        return
    if stage_file is not None and stage_identity is not None:
        remove_if_owned(stage_file, stage_identity)


def _publish_staged(staged, target, *, authorize=None):
    """Publish exclusively staged file ``staged`` to non-existing ``target`` via ``shared_replace.publish_new``
    without overwriting existing files or following symlinks. Re-runs ``authorize()`` inside ``verify`` on every
    attempt (including Windows retries) and returns the published file's ``(st_dev, st_ino)`` identity."""
    staged_info = os.lstat(staged)
    if nofollow.is_link(staged_info) or not stat.S_ISREG(staged_info.st_mode):
        raise ValueError("Staged output file is not a regular file")
    staged_identity = (staged_info.st_dev, staged_info.st_ino)

    def verify_target():
        if authorize is not None:
            authorize()
        check_no_link_ancestors(target, include_leaf=True, label="output")
        if os.path.lexists(target):
            raise FileExistsError(f"output file already exists ({target.name}); refusing to overwrite")

    try:
        copied_identity = shared_replace.publish_new(staged, target, verify=verify_target, told=False)
    except FileExistsError:
        raise ValueError(f"output file already exists ({target.name}); refusing to overwrite") from None
    return copied_identity or staged_identity


def _prepare_cli_stage(options, *, is_read, state_directory, environ):
    """Prepare safe staging target for standalone CLI ``--file``:
    * reads open ``source`` directly (zero writes; ``--output`` refused),
    * ``--in-place`` edits ``source`` directly,
    * ``--output`` or default working copy from an existing source copies atomically (``O_CREAT|O_EXCL``) into
      a short sibling temp file (preserving ``//`` relative paths!) and tracks its inode identity;
    * blank new ``--output`` reserves an exclusive ``0o700`` staging subdirectory (``mkdir(exist_ok=False)``)
      so concurrent blank jobs never collide.
    Returns ``(source, work_target, final_target, is_staged, stage_dir, stage_dir_id, stage_identity)``.
    """
    output_raw = getattr(options, "output", None)
    in_place = bool(getattr(options, "in_place", False))
    if output_raw and in_place:
        raise ValueError("Specify either --output or --in-place, not both")
    if is_read and output_raw:
        raise ValueError("--output cannot be used with read-only calls")
    source_must_exist = is_read or (not output_raw and not in_place)
    source = _check_blend_path(
        options.blend_file, must_exist=source_must_exist, require_absolute=False,
        label="file", state_directory=state_directory, environ=environ,
    )
    if is_read:
        return source, source, source, False, None, None, None
    if in_place:
        if os.path.lexists(source):
            fd, _info = open_verified_blend(source, label="file", state_directory=state_directory, environ=environ)
            os.close(fd)
        return source, source, source, False, None, None, None
    if output_raw:
        final_target = _check_blend_path(
            output_raw, must_exist=False, require_absolute=False,
            label="output", state_directory=state_directory, environ=environ,
        )
        if os.path.lexists(final_target):
            raise ValueError(f"output file already exists ({final_target.name}); choose a new path or use --in-place")
        parent_dir = final_target.parent
    else:
        final_target = None  # Chosen atomically at publish time beside source.
        parent_dir = source.parent
    if os.path.lexists(source):
        for candidate in _stage_file_candidates(parent_dir):
            if os.path.lexists(candidate):
                continue
            try:
                _mode, identity = copy_blend_exclusive(
                    source, candidate, state_directory=state_directory, environ=environ, return_identity=True,
                )
                return source, candidate, final_target, True, None, None, identity
            except FileExistsError:
                continue
        raise ValueError("Could not allocate a temporary staging file in the output folder")
    # Blank new scene: atomically reserve an exclusive 0o700 staging directory so concurrent blank jobs never race.
    stage_dir, staged, stage_dir_id = _reserve_stage_dir(parent_dir)
    return source, staged, final_target, True, stage_dir, stage_dir_id, None


def run_cli(options, request, state_directory, environ=None, *, worker_factory=None, client=None):
    """Standalone ``angelo --file <path.blend> ...`` execution (zero GUI required)."""
    from . import external_background
    environ = os.environ if environ is None else environ
    roots = _projection_roots(state_directory, environ)
    command = request["command"]
    reads, edits = external_background.background_tools()
    allowed = reads | edits

    if command == "tools":
        denied = external_background.check_policy(state_directory, client, environ, steering=False)
        if denied is not None:
            return protocol.envelope("refused", denied[1], toolset_version=TOOLSET_VERSION)
        from .external_mcp_tools import DIRECT_MCP_TOOLS
        bg_tools = [t for t in DIRECT_MCP_TOOLS if t["name"] in allowed]
        return protocol.envelope("ok", f"{len(bg_tools)} background-mode tools",
                                 toolset_version=TOOLSET_VERSION, result={"mode": "background", "tools": bg_tools})

    if command == "status":
        denied = external_background.check_policy(state_directory, client, environ, steering=False)
        if denied is not None:
            return protocol.envelope("refused", denied[1], toolset_version=TOOLSET_VERSION)
        try:
            source = _check_blend_path(
                options.blend_file, must_exist=not (options.output or options.in_place),
                label="file", state_directory=state_directory, environ=environ,
            )
        except ValueError as error:
            return protocol.envelope("invalid", str(error), toolset_version=TOOLSET_VERSION)
        return protocol.envelope("ok", "Background file mode ready", toolset_version=TOOLSET_VERSION, result={
            "mode": "background", "file": str(source), "exists": source.is_file(),
            "read_tools": len(reads), "edit_tools": len(edits),
        })

    if command not in ("call", "batch"):
        return protocol.envelope("invalid",
                                 f"Command {command!r} is not supported with --file; use status, tools, call, or batch",
                                 toolset_version=TOOLSET_VERSION)

    if command == "call":
        args = request["args"]
        if args.get("part"):
            return protocol.envelope("invalid", "--part requires a running Angelo instance (omit --file)",
                                     toolset_version=TOOLSET_VERSION)
        steps = [{"tool": args["tool"], "arguments": args["arguments"]}]
    else:
        steps = request["args"].get("calls")
        if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_BATCH_CALLS:
            return protocol.envelope("invalid", f"batch requires 1-{MAX_BATCH_CALLS} calls",
                                     toolset_version=TOOLSET_VERSION)

    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("tool"), str):
            return protocol.envelope("invalid", "Each call must be {tool, arguments?}", toolset_version=TOOLSET_VERSION)
        tool = step["tool"]
        if tool not in allowed:
            return protocol.envelope("refused",
                                     f"Tool {tool!r} does not run in standalone --background file mode",
                                     toolset_version=TOOLSET_VERSION)
        if "arguments" in step and step["arguments"] is not None and not isinstance(step["arguments"], dict):
            return protocol.envelope("invalid", "arguments must be a JSON object", toolset_version=TOOLSET_VERSION)

    has_edit = any(step["tool"] not in reads for step in steps)
    expected_stamp = external_background.app_connection_stamp(state_directory, client) if client else None
    denied = external_background.check_policy(
        state_directory, client, environ, steering=has_edit, expected_stamp=expected_stamp,
    )
    if denied is not None:
        return protocol.envelope("refused", denied[1], toolset_version=TOOLSET_VERSION)

    try:
        source, work_target, final_target, is_staged, stage_dir, stage_dir_id, stage_identity = _prepare_cli_stage(
            options, is_read=not has_edit, state_directory=state_directory, environ=environ,
        )
    except (ValueError, OSError) as error:
        return protocol.envelope("invalid", _project_text(error, roots), toolset_version=TOOLSET_VERSION)

    worker_client = external_background.WorkerDirectClient(work_target, environ=environ, worker_factory=worker_factory)
    published = False
    saved_to = None
    partial_in_place = False
    outcomes = []
    edit_succeeded = False
    edit_saved_in_place = False
    all_succeeded = True
    last_code, last_message, last_result = "ok", "ok", None
    revoked_mid_run = False
    last_edit_idx = max((i for i, s in enumerate(steps) if s["tool"] not in reads), default=-1)

    def authorize_publish():
        denied_now = external_background.check_policy(
            state_directory, client, environ, steering=True, expected_stamp=expected_stamp,
        )
        if denied_now is not None:
            code = "unavailable" if denied_now[0] in ("not_connected", "unavailable") else "refused"
            raise _PublishDeniedError(code, denied_now[1])

    try:
        worker_client.start()
        external_background._vet_background_source(
            worker_client, source, work_target, state_directory=state_directory, environ=environ,
        )
        call_accepts_defer = external_background._accepts_kwarg(worker_client.call, "defer_save")
        for idx, step in enumerate(steps):
            step_tool = step["tool"]
            step_args = step.get("arguments") or {}
            step_is_edit = step_tool not in reads
            step_denied = external_background.check_policy(
                state_directory, client, environ, steering=step_is_edit, expected_stamp=expected_stamp,
            )
            if step_denied is not None:
                revoked_mid_run = True
                # Never emit retry:same_id_later if an earlier --in-place edit already saved to disk.
                if edit_saved_in_place:
                    last_code = "refused"
                else:
                    last_code = "unavailable" if step_denied[0] in ("not_connected", "unavailable") else "refused"
                last_message = step_denied[1]
                outcomes.append({"tool": step_tool, "code": last_code,
                                 "message": _project_text(last_message, roots), "result": None})
                all_succeeded = False
                break
            # Defer redundant intermediate saves: staged runs flush once before publish, and multi-edit
            # --in-place batches flush on the final edit step (keeping earlier failures non-destructive).
            step_defer_save = bool(step_is_edit and call_accepts_defer and (is_staged or idx < last_edit_idx))
            if step_defer_save:
                last_code, last_message, last_result = worker_client.call(step_tool, step_args, defer_save=True)
            else:
                last_code, last_message, last_result = worker_client.call(step_tool, step_args)
            projected = external_requests.project(last_result, roots) if last_result is not None else None
            outcomes.append({"tool": step_tool, "code": last_code,
                             "message": _project_text(last_message, roots), "result": projected})
            if step_is_edit and last_code == "ok":
                edit_succeeded = True
                if not is_staged and (not step_defer_save or getattr(worker_client, "last_call_saved", False)):
                    edit_saved_in_place = True
            if last_code != "ok":
                all_succeeded = False
                break
        if all_succeeded and edit_succeeded:
            if is_staged:
                authorize_publish()
                worker_client.save(if_dirty=True)
                worker_client.stop(save_dirty=False)
                if final_target is None:
                    for candidate in _working_copy_candidates(source):
                        if os.path.lexists(candidate):
                            continue
                        try:
                            _publish_staged(work_target, candidate, authorize=authorize_publish)
                            saved_to = candidate
                            published = True
                            break
                        except (FileExistsError, ValueError):
                            continue
                    if not published:
                        raise ValueError("Too many working copies already exist beside this file")
                else:
                    _publish_staged(work_target, final_target, authorize=authorize_publish)
                    saved_to = final_target
                    published = True
            else:
                authorize_publish()
                worker_client.save(if_dirty=True)
                worker_client.stop(save_dirty=False)
                saved_to = source
        else:
            worker_client.stop(save_dirty=False)
            if not all_succeeded and edit_saved_in_place:
                partial_in_place = True
                saved_to = source
                # Suppress any retry hint (e.g. same_id_later / after_observe / poll) once --in-place edits saved.
                if protocol.RETRY.get(last_code) != "never" or last_code == "not_applied":
                    last_code = "refused" if revoked_mid_run else "tool_failed"
    except _PublishDeniedError as error:
        if edit_saved_in_place:
            partial_in_place = True
            saved_to = source
            last_code = "refused"
        else:
            last_code = error.code
        last_message = error.message
        all_succeeded = False
    except ValueError as error:
        if edit_saved_in_place:
            payload = {"mode": "background", "file": str(source), "saved_to": str(source),
                       "partial_changes_possible": True, "calls": outcomes}
            return protocol.envelope("tool_failed",
                                     _project_text(f"{error} (earlier edits already saved in place)", roots),
                                     toolset_version=TOOLSET_VERSION, result=payload)
        return protocol.envelope("invalid", _project_text(error, roots), toolset_version=TOOLSET_VERSION)
    except Exception as error:  # noqa: BLE001
        if edit_saved_in_place:
            payload = {"mode": "background", "file": str(source), "saved_to": str(source),
                       "partial_changes_possible": True, "calls": outcomes}
            return protocol.envelope("uncertain",
                                     _project_text(f"Background worker failed after saving edits in place: {error}", roots),
                                     toolset_version=TOOLSET_VERSION, result=payload)
        return protocol.envelope("unavailable", _project_text(f"Background worker failed: {error}", roots),
                                 toolset_version=TOOLSET_VERSION)
    finally:
        worker_client.stop(save_dirty=False)
        if is_staged:
            if getattr(worker_client, "file_identity_unknown", False):
                current_identity = None
            else:
                current_identity = getattr(worker_client, "file_identity", None) or stage_identity
            _cleanup_stage(
                None if published else work_target, stage_dir,
                dir_identity=stage_dir_id, stage_identity=current_identity,
            )

    if command == "batch":
        payload = {"mode": "background", "file": str(source), "calls": outcomes}
        if saved_to is not None:
            payload["saved_to"] = str(saved_to)
        if partial_in_place:
            payload["partial_changes_possible"] = True
        msg = (f"Ran {len(outcomes)} background call(s)" if last_code == "ok"
               else _project_text(last_message, roots))
        if partial_in_place:
            msg = f"{msg} (earlier batch steps already saved changes in place)"
        return protocol.envelope(last_code, msg, toolset_version=TOOLSET_VERSION, result=payload)

    projected_last = outcomes[0]["result"] if outcomes else None
    if isinstance(projected_last, dict):
        projected_last["mode"] = "background"
        projected_last["file"] = str(source)
        if saved_to is not None:
            projected_last["saved_to"] = str(saved_to)
        if partial_in_place:
            projected_last["partial_changes_possible"] = True
    return protocol.envelope(last_code, _project_text(last_message, roots),
                             toolset_version=TOOLSET_VERSION, result=projected_last)
