# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-UI ``--background`` headless file mode for MCP (``angelo_open_file mode='background'``) and
standalone CLI (``angelo --file <path.blend> call|batch ...``) (2.4.0).

Runs an isolated ``Angelo --background`` worker via ``worker_direct_client.WorkerDirectClient``:
* Works on macOS, Linux, and Windows, even while Angelo's GUI window is already open (never contends
  with ``gui.lock`` or the running GUI's socket).
* Zero inner LLM provider: executes all worker-compatible typed reads, views, checks, recipes, and
  bounded scene programs directly at native speed.
* Safe by default: edits write to an atomically claimed (``O_CREAT|O_EXCL``) non-clobbering working
  copy beside the source file unless ``output`` (which must not already exist) or ``in_place=True``
  is explicitly requested; read-only calls touch zero extra files on disk and never save.
* Hardened paths: rejects relative paths in MCP, symlinks/junctions anywhere in the path, Angelo
  private/state roots, FIFOs/special files, non-``.blend`` magic headers, and oversized files;
  preserves source permissions on working copies.
* Honors ``ANGELO_DISABLE_LOCAL_CLI=1``, ``managed_policy`` (``AllowLocalCLIAccess``,
  ``AllowExternalApps``, ``ExternalApps``, ``AllowExternalAppSteering``, ``RequireAskForEdits``,
  ``AllowAutoApproval``), per-app approval floors (``ASK`` / ``READ_ONLY``), and live connection
  revocation (Disconnect / reconnect immediately stops an open background session).

Standard library + pure-Python Angelo modules only; no ``bpy``.
"""

import os
import threading
import time
from pathlib import Path

from . import external_cli_protocol as protocol, external_requests, nofollow, worker_refusals  # noqa: F401
from .external_background_cli import (  # noqa: F401 - re-exported for callers/tests.
    MAX_BATCH_CALLS, _B36, _PublishDeniedError, _cleanup_stage, _prepare_cli_stage, _publish_staged,
    _rand_b36, _reserve_stage_dir, _stage_dir_candidates, _stage_file_candidates, run_cli,
)
from .external_background_paths import (  # noqa: F401 - re-exported for callers/tests.
    MAX_BLEND_COPY_BYTES, _DARWIN_SYSTEM_LINKS, _accepts_kwarg, _check_blend_path, _claim_working_copy,
    _is_private_path, _private_root_paths, _private_root_snapshot, _project_text, _projection_roots,
    _same_file, _verify_owned_target, _within, _working_copy_candidates, app_connection_stamp,
    check_no_link_ancestors, check_policy, copy_blend_exclusive, open_verified_blend,
    prepare_target, prepare_target_plan, remove_if_owned,
)
from .routing import TOOLSET_VERSION
from .worker_direct_client import WorkerDirectClient
from .worker_script import SCRIPT

BACKGROUND_NEXT = (
    "Angelo is running on this file in zero-UI --background mode (works even while Angelo's GUI is open). "
    "Direct typed tools (scene queries, views, checks, recipes, scene programs), angelo_import_file "
    "(FBX/GLB/glTF/OBJ/STL), and angelo_export_file (target='ROBLOX'/'GODOT'/'UNITY'/'UNREAL' or raw "
    "GLB/FBX/USD/OBJ/ABC/BLEND) now run against this file with zero inner LLM overhead. Call angelo_close_file when done."
)
BACKGROUND_READ_ONLY_NEXT = (
    "Angelo is running on this file in zero-UI --background read-only mode (your approval mode or organization "
    "policy restricts unattended edits; no working copy was written). Read-only inspection, views, and checks "
    "run directly; open the file in Angelo's window for edits. Call angelo_close_file when finished."
)

IDLE_SECONDS = 30 * 60.0                        # 30-minute idle timeout for persistent MCP background sessions.


def background_tools():
    """``(reads, edits)`` supported in ``--background`` headless mode (no unreviewed Python)."""
    reads, edits = worker_refusals.worker_tools()
    return frozenset(reads), frozenset(edits - {SCRIPT})


def _vet_background_source(client, source, target, *, state_directory=None, environ=None):
    """Fail-closed vetting of an opened ``.blend`` in background mode:
    * Refuses any unpacked linked ``bpy.data.libraries`` pointing inside Angelo's private roots or through symlinks.
    * Refuses any unpacked external asset filepaths pointing inside Angelo's private roots.
    * When copying into a different directory than ``source``, refuses unpacked relative ``//`` assets."""
    if not os.path.lexists(source):
        return
    vet_fn = getattr(client, "vet_source", None)
    if vet_fn is None:
        return
    cross_dir = source.parent.resolve() != target.parent.resolve()
    proots, pfamilies = _private_root_snapshot(state_directory=state_directory, environ=environ)
    if _accepts_kwarg(vet_fn, "private_roots"):
        vet = vet_fn(
            check_relative=cross_dir,
            source_dir=source.parent,
            state_directory=state_directory,
            private_roots=proots,
            private_families=pfamilies,
        )
    else:
        vet = vet_fn(check_relative=cross_dir)
    if not isinstance(vet, dict):
        raise RuntimeError("Source vetting returned an unexpected response")
    if vet.get("relative_linked_libraries"):
        raise ValueError("This .blend has a relative linked library that would break in a different folder")
    if vet.get("unresolvable_libraries"):
        raise ValueError("This .blend links a library with an unresolvable path")
    if vet.get("symlink_libraries"):
        raise ValueError("linked library path must not contain symbolic links or junctions "
                         "(background mode does not follow symbolic links in linked libraries)")
    if vet.get("private_libraries"):
        raise ValueError("This .blend links a library inside Angelo's private state folders")
    if vet.get("private_assets"):
        raise ValueError("This .blend references an external asset inside Angelo's private state folders")

    if not vet.get("vetted_in_worker"):
        def _resolve_ext_path(entry):
            if isinstance(entry, dict):
                raw_abs = entry.get("abspath") or ""
                raw_fp = entry.get("filepath") or ""
            else:
                raw_abs, raw_fp = "", str(entry or "")
            if raw_abs:
                candidate = Path(raw_abs)
                if candidate.is_absolute():
                    return candidate, raw_fp
            if not raw_fp:
                return None, ""
            if raw_fp.startswith("//"):
                return (source.parent / raw_fp[2:]), raw_fp
            candidate = Path(raw_fp)
            if candidate.is_absolute():
                return candidate, raw_fp
            # Non-'//' relative path (e.g. ../secret.blend or Windows drive-relative): resolve against source.parent
            # (never skip vetting!).
            return Path(os.path.abspath(str(source.parent / raw_fp))), raw_fp

        for lib in vet.get("linked_libraries") or ():
            resolved_lib, raw_fp = _resolve_ext_path(lib)
            if not raw_fp:
                continue
            if raw_fp.startswith("//") and cross_dir:
                raise ValueError("This .blend has a relative linked library that would break in a different folder")
            if resolved_lib is None or not resolved_lib.is_absolute():
                raise ValueError("This .blend links a library with an unresolvable path")
            try:
                check_no_link_ancestors(resolved_lib, include_leaf=True, label="linked library")
            except ValueError as error:
                raise ValueError(
                    f"{error} (background mode does not follow symbolic links in linked libraries)"
                ) from None
            if _is_private_path(resolved_lib, state_directory=state_directory, environ=environ):
                raise ValueError("This .blend links a library inside Angelo's private state folders")
        for item in vet.get("external_paths") or ():
            resolved_ext, raw_fp = _resolve_ext_path(item)
            if not raw_fp or resolved_ext is None:
                continue
            if resolved_ext.is_absolute() and _is_private_path(
                    resolved_ext, state_directory=state_directory, environ=environ):
                raise ValueError("This .blend references an external asset inside Angelo's private state folders")
    if cross_dir and vet.get("relative_paths"):
        items = ", ".join(vet["relative_paths"][:4])
        raise ValueError(
            f"This .blend has unpacked relative ('//') external assets ({items}) that would break if copied into a "
            "different folder; place output in the source folder or pack external assets first"
        )


class BackgroundSession:
    """One persistent ``--background`` file session owned by the MCP launcher."""

    def __init__(self, source, target, *, in_place=False, read_only=False, environ=None, state_directory=None,
                 client_label=None, worker_factory=None, idle_seconds=IDLE_SECONDS, on_expired=None,
                 stage_blank=False, created_identity=None, preview=False):
        self.source = Path(source)
        self.target = Path(target)
        self.in_place = bool(in_place)
        self.read_only = bool(read_only)
        self.preview_enabled = bool(preview)
        self._preview = None
        self.environ = os.environ if environ is None else environ
        self.state_directory = Path(state_directory) if state_directory else None
        self.client_label = client_label
        self._worker_factory = worker_factory
        self._stage_blank = bool(stage_blank)
        self.created_identity = created_identity
        self._connection_stamp = (app_connection_stamp(self.state_directory, self.client_label)
                                  if self.state_directory and self.client_label else None)
        self.client = WorkerDirectClient(self.target, environ=self.environ, worker_factory=worker_factory)
        self.started_at = time.monotonic()
        self.last_used = self.started_at
        self.idle_seconds = float(idle_seconds) if idle_seconds is not None else IDLE_SECONDS
        self._on_expired = on_expired
        self.dirty_calls = 0
        self._closed = False
        self._exported_blends = set()
        self._lock = threading.RLock()
        self._idle_timer = None

    def _touch_used(self):
        with self._lock:
            if not self._closed:
                self.last_used = time.monotonic()
                self._schedule_idle_check()

    def _schedule_idle_check(self):
        if self._closed or self.idle_seconds <= 0:
            return
        if self._idle_timer is not None:
            self._idle_timer.cancel()
        remaining = max(0.05, self.idle_seconds - (time.monotonic() - self.last_used))
        timer = threading.Timer(remaining, self._check_idle_timer)
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def _check_idle_timer(self):
        expired = False
        with self._lock:
            if self._closed:
                return
            if time.monotonic() - self.last_used >= self.idle_seconds:
                expired = True
            else:
                self._schedule_idle_check()
        if expired:
            self.close()
            if callable(self._on_expired):
                try:
                    self._on_expired(self)
                except Exception:  # noqa: BLE001
                    pass

    def is_expired(self):
        with self._lock:
            return self._closed or (self.idle_seconds > 0 and time.monotonic() - self.last_used >= self.idle_seconds)

    def _check_live_connection(self, *, steering):
        if self.state_directory is None:
            return None
        denied = check_policy(
            self.state_directory, self.client_label, self.environ,
            steering=steering, expected_stamp=self._connection_stamp,
        )
        if denied is not None and denied[0] in ("not_connected", "unavailable"):
            # Disconnected or reconnected with a new key: immediately revoke & stop without saving.
            self.close(save_on_close=False)
            if callable(self._on_expired):
                try:
                    self._on_expired(self)
                except Exception:  # noqa: BLE001
                    pass
        return denied

    def open(self):
        if self._stage_blank:
            # Initialize a brand-new blank .blend inside an atomically reserved 0o700 staging directory, then
            # publish exclusively to self.target so concurrent jobs never collide and a foreign file/symlink
            # arriving at self.target can never be overwritten or unlinked.
            stage_dir, staged, stage_dir_id = _reserve_stage_dir(self.target.parent)
            init_client = WorkerDirectClient(staged, environ=self.environ, worker_factory=self._worker_factory)
            published = False

            def _authorize_blank():
                if self.state_directory is None:
                    return
                denied = check_policy(
                    self.state_directory, self.client_label, self.environ,
                    steering=True, expected_stamp=self._connection_stamp,
                )
                if denied is not None:
                    raise _PublishDeniedError(denied[0], denied[1])

            try:
                init_client.start()
                init_client.stop(save_dirty=False)
                self.created_identity = _publish_staged(staged, self.target, authorize=_authorize_blank)
                published = True
            finally:
                init_client.stop(save_dirty=False)
                _cleanup_stage(None if published else staged, stage_dir, dir_identity=stage_dir_id)
            self._stage_blank = False
        _verify_owned_target(self.target, self.created_identity)
        self.client.start()
        try:
            _vet_background_source(
                self.client, self.source, self.target,
                state_directory=self.state_directory, environ=self.environ,
            )
        except BaseException:
            self.client.stop(save_dirty=False)
            raise
        self._touch_used()
        if self.preview_enabled:
            self._start_preview()
        return self.status()

    def _start_preview(self):
        with self._lock:
            if self._closed or self._preview is not None:
                return
        from .headless_preview import LocalHeadlessPreview
        preview = LocalHeadlessPreview()
        with self._lock:
            if self._closed or self._preview is not None:
                discard = preview
            else:
                self._preview = preview
                discard = None
        if discard is not None:
            try:
                discard.close()
            except Exception:  # noqa: BLE001
                pass
            return
        self._refresh_preview(force=True)

    def _refresh_preview(self, *, force=False):
        with self._lock:
            preview = self._preview
        if preview is None or preview.closed:
            return
        export_fn = getattr(self.client, "export_preview", None)
        if not callable(export_fn):
            return
        try:
            snap = export_fn(force=force)
            if snap:
                preview.publish_from_result(snap)
        except Exception:  # noqa: BLE001 - preview refresh never fails a scene tool call
            pass

    def status(self):
        with self._lock:
            closed = self._closed
            if not closed and self.idle_seconds > 0 and time.monotonic() - self.last_used >= self.idle_seconds:
                closed = True
        if closed:
            self.close()
            if callable(self._on_expired):
                try:
                    self._on_expired(self)
                except Exception:  # noqa: BLE001
                    pass
            return {"closed": True, "alive": False, "mode": "background"}
        denied = self._check_live_connection(steering=False)
        if denied is not None and denied[0] in ("not_connected", "unavailable"):
            return {"closed": True, "alive": False, "mode": "background", "revoked": denied[1]}
        info = {
            "file": str(self.source),
            "working_file": str(self.target),
            "mode": "background",
            "in_place": self.in_place,
            "read_only": self.read_only,
            "alive": self.client.alive(),
            "revision": self.client.revision,
        }
        with self._lock:
            preview = self._preview
        if preview is not None and not preview.closed:
            info["live_preview_url"] = preview.url
            info["preview_version"] = preview.version
        return info

    def call(self, tool, arguments, *, deliver_out=None):
        """Run one direct tool against this background file; returns a CLI-shaped envelope dict."""
        if self.is_expired():
            self.close()
            if callable(self._on_expired):
                try:
                    self._on_expired(self)
                except Exception:  # noqa: BLE001
                    pass
            return protocol.envelope("unavailable", "This background file session closed after being idle.",
                                     toolset_version=TOOLSET_VERSION, result={"reason": "no_file"})
        reads, _edits = background_tools()
        steering = tool not in reads
        if steering and self.read_only:
            return protocol.envelope("refused",
                                     "This background session is read-only; open the file in Angelo's window to edit.",
                                     toolset_version=TOOLSET_VERSION)
        denied = self._check_live_connection(steering=steering)
        if denied is not None:
            code, message = denied
            cli_code = ("refused" if code == "organization_policy"
                        else "unavailable" if code not in protocol.EXIT_CODES else code)
            result = {"reason": code} if code in ("organization_policy", "not_connected") else None
            return protocol.envelope(cli_code, message, toolset_version=TOOLSET_VERSION, result=result)
        with self._lock:
            if self._closed:
                return protocol.envelope("unavailable", "This background file session has closed.",
                                         toolset_version=TOOLSET_VERSION)
            self.last_used = time.monotonic()
            self._schedule_idle_check()
        if tool == "angelo_job_start":
            from . import worker_render
            return worker_render.background_session_job_start(self, arguments)
        code, message, result = self.client.call(tool, arguments, deliver_out=deliver_out)
        self._touch_used()
        if steering and code == "ok":
            with self._lock:
                self.dirty_calls += 1
                has_preview = self._preview is not None
            if has_preview:
                self._refresh_preview(force=True)
        roots = _projection_roots(self.state_directory, self.environ)
        projected_result = external_requests.project(result, roots) if result is not None else None
        projected_message = _project_text(message, roots)
        return protocol.envelope(code, projected_message, toolset_version=TOOLSET_VERSION, result=projected_result)

    def export_file(self, *, target=None, export_format="AUTO", output=None, selection_only=False, overwrite=False):
        """Export the background scene to a confined file beside the working ``.blend`` (Option A)."""
        if self.is_expired():
            self.close()
            if callable(self._on_expired):
                try:
                    self._on_expired(self)
                except Exception:  # noqa: BLE001
                    pass
            return protocol.envelope("unavailable", "This background file session closed after being idle.",
                                     toolset_version=TOOLSET_VERSION, result={"reason": "no_file"})
        if self.read_only:
            return protocol.envelope("refused", "This background session is read-only; open the file in Angelo's window to export.", toolset_version=TOOLSET_VERSION)
        denied = self._check_live_connection(steering=True)
        if denied is not None:
            code, message = denied
            cli_code = "refused" if code == "organization_policy" else ("unavailable" if code not in protocol.EXIT_CODES else code)
            return protocol.envelope(cli_code, message, toolset_version=TOOLSET_VERSION,
                                     result={"reason": code} if code in ("organization_policy", "not_connected") else None)
        from . import worker_export
        roots = _projection_roots(self.state_directory, self.environ)
        try:
            out_path, norm_target, fmt = worker_export.prepare_background_output(
                self.target.parent, target=target, export_format=export_format, output=output,
                overwrite=bool(overwrite), state_directory=self.state_directory, environ=self.environ,
            )
            if overwrite and (
                worker_export._same_file_or_path(out_path, self.source)
                or worker_export._same_file_or_path(out_path, self.target)
            ):
                raise ValueError("Export output path must not overwrite the open source or working .blend file")
            if overwrite and fmt == "BLEND" and os.path.lexists(out_path):
                if not any(worker_export._same_file_or_path(out_path, p) for p in self._exported_blends):
                    raise ValueError("overwrite=true for BLEND may only replace a .blend exported by this session")
        except ValueError as error:
            return protocol.envelope("invalid", _project_text(str(error), roots), toolset_version=TOOLSET_VERSION)
        with self._lock:
            if self._closed:
                return protocol.envelope("unavailable", "This background file session has closed.",
                                         toolset_version=TOOLSET_VERSION)
            self.last_used = time.monotonic()
            self._schedule_idle_check()
        try:
            report = self.client.export_file(out_path, target=norm_target, export_format=fmt,
                                             selection_only=bool(selection_only), overwrite=bool(overwrite))
        except Exception as error:  # noqa: BLE001
            return protocol.envelope("unavailable", _project_text(f"Background export failed: {error}", roots),
                                     toolset_version=TOOLSET_VERSION)
        finally:
            self._touch_used()
        if fmt == "BLEND":
            self._exported_blends.add(out_path.resolve(strict=False))
        if isinstance(report, dict) and report.get("exported_path"):
            try:
                rel = Path(report["exported_path"]).resolve().relative_to(self.target.parent.resolve()).as_posix()
                report = dict(report, relative_path=rel)
            except (OSError, ValueError):
                pass
        projected = external_requests.project(report, roots) if report is not None else None
        shown_out = (projected or {}).get("relative_path") or (projected or {}).get("exported_path") or out_path.name
        return protocol.envelope("ok", _project_text(f"Exported {fmt} to {shown_out}", roots),
                                 toolset_version=TOOLSET_VERSION, result=projected)

    def import_file(self, source_file, *, asset_format=None, scale=1.0, max_objects=64, max_vertices=250_000):
        from . import worker_import
        return worker_import.background_session_import(
            self, source_file=source_file, asset_format=asset_format, scale=scale,
            max_objects=max_objects, max_vertices=max_vertices)

    def close(self, *, save_on_close=True):
        with self._lock:
            if self._closed:
                return {
                    "closed": str(self.source),
                    "saved_to": str(self.target) if not self.read_only else None,
                    "mode": "background",
                }
            self._closed = True
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            dirty = self.dirty_calls
            preview = self._preview
            self._preview = None
        if preview is not None:
            try:
                preview.close()
            except Exception:  # noqa: BLE001
                pass
        # Re-verify connection stamp before saving on close so a disconnected app never flushes edits.
        if save_on_close and not self.read_only and self.state_directory is not None and self.client_label:
            stamp = app_connection_stamp(self.state_directory, self.client_label)
            if stamp is None or (self._connection_stamp is not None and (stamp[0], stamp[1], stamp[3]) != (
                    self._connection_stamp[0], self._connection_stamp[1], self._connection_stamp[3])):
                save_on_close = False
        save_dirty = bool(save_on_close and not self.read_only and (dirty > 0 or not self.target.is_file()))
        self.client.stop(save_dirty=save_dirty)
        return {
            "closed": str(self.source),
            "saved_to": str(self.target) if not self.read_only else None,
            "mode": "background",
        }
