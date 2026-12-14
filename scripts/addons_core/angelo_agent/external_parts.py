# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parallel external-subagent part workers (2.4.0), mixed into ``external_host.ExternalHost``.

Lets an external coding agent (or multiple concurrent external subagents) open isolated
``--background`` Blender workers (``angelo_part_open``), run worker-compatible direct tools
on each part concurrently (``part="p1"``, ``part="p2"``, ... with zero inner LLM and zero
main-thread blocking), inspect part bounds/sizes (``angelo_part_list``), merge finished
parts into the main scene in one Undo step (``angelo_part_merge``), and close workers
(``angelo_part_close``).

Security & approval guarantees:
* Part workers run in unique, owner-only (``0o700`` on every level) directories under
  ``<state>/parallel/external/<label>/``; stale directories are swept on startup.
* ``source_file`` rejects private/state roots, symlinks/junctions anywhere in the path, FIFOs,
  non-``.blend`` headers, and oversized files; copies happen off the main thread into an
  ``O_CREAT|O_EXCL`` ``0o600`` file and are vetted inside the ``--disable-autoexec`` worker
  against scripted Python drivers, auto-run text scripts, and broken relative ``//`` assets.
* Unattended part opens and mutating part edits enforce effective Auto mode, C's
  ``grant_authority.chat_in_auto``, and org policy (``RequireAskForEdits``, ``AllowAutoApproval``).
* ``angelo_part_merge`` reserves parts off the main thread (never stalling the UI pump on saves)
  and commits through ``Controller.request_tool(..., "angelo_workers_merge", ...)`` — inheriting
  Blender's guarded Undo operator, ``edit_tool_hold``, ``job_host.guard``, ``recovery_barrier``,
  request checkpoints, ``again=True`` human approval cards, and ``forbid_scripts`` driver vetting.
* All part operations share ``DirectChannels``' unified ``(label, call_id)`` idempotency ledger.

No ``bpy`` at import.
"""

from collections import OrderedDict
import threading
import time

from . import edit_tool_hold, external_direct, grant_authority, job_host, main_wake, managed_policy
from . import native_programs, parallel_access, parallel_sessions, trusted_scripts, worker_merge
from . import worker_places, worker_process
from .chat_settings import clean_options
from .external_parts_fs import (  # noqa: F401 - re-exported for callers/tests.
    _OWNER_FILE,
    _SLUG,
    _allocate_part_dir,
    _convert_placements,
    _ensure_private_tree,
    _finite_number,
    _layout_bounds,
    _layout_size,
    _layout_summary,
    _part_owner_alive,
    _remove_part_dir,
    _rotated_scaled_min_z,
    _slug,
    _validate_source_blend,
    _write_part_owner,
)
from .external_parts_merge import STOP_JOIN_SECONDS, _PartMergeMixin  # noqa: F401
from .external_parts_ops import _PartOpsMixin
from .worker_direct_client import WorkerDirectClient

MAX_PARTS_HARD = 8


class PartChannels(_PartMergeMixin, _PartOpsMixin):
    """Mixed into ``ExternalHost``: parallel external-subagent part worker management."""

    def _plock(self):
        lock = getattr(self, "_parts_lock", None)
        if lock is None:
            lock = self._parts_lock = threading.RLock()
        return lock

    def _app_parts_locked(self, label):
        return self._parts.setdefault(label, {"items": OrderedDict()})

    def _next_part_number_locked(self, label):
        counters = getattr(self, "_part_counters", None)
        if counters is None:
            counters = self._part_counters = {}
        num = counters.get(label, 0) + 1
        counters[label] = num
        return num

    def _part_limit(self):
        """Shared worker limit from ``parallel_access.worker_limit()``; ``0`` means disabled."""
        try:
            limit = int(parallel_access.worker_limit())
        except Exception:  # noqa: BLE001
            limit = 4
        if limit <= 0:
            return 0
        return min(MAX_PARTS_HARD, limit)

    def _occupied_workers_locked(self):
        """Total live/starting/stopping workers across built-in parallel agents AND all connected apps."""
        try:
            live_procs = set(worker_process.live())
        except Exception:  # noqa: BLE001
            live_procs = set()
        try:
            base_occupied = worker_places.occupied()
        except Exception:  # noqa: BLE001
            base_occupied = len(live_procs)
        extra_external = 0
        for bucket in self._parts.values():
            for rec in bucket["items"].values():
                if rec["state"] in ("starting", "ready", "merging"):
                    worker_obj = getattr(rec["client"], "worker", None)
                    if worker_obj not in live_procs:
                        extra_external += 1
        return base_occupied + extra_external

    def _part_client_factory(self):
        return getattr(self.env, "part_client_factory", None) or (
            lambda path: WorkerDirectClient(path, environ=self.environ)
        )

    def _part_root(self, label):
        return _ensure_private_tree(self.env.state_directory(), "parallel", "external", label)

    def _is_merged(self, rec, controller=None):
        if controller is not None:
            try:
                if parallel_sessions.part_in_file(str(rec["path"]), controller):
                    return True
                # When running inside Blender (bpy available), trust scene record so Undo clears merged state.
                import bpy  # noqa: F401
                return False
            except ImportError:
                pass
        return bool(rec["merged"])

    def _part_summary(self, part_id, rec, controller=None):
        info = _layout_summary(rec["client"].layout)
        return {
            "part": part_id,
            "name": rec["name"],
            "state": rec["state"],
            "busy": bool(rec["in_flight"] > 0 or rec["client"].busy or rec["state"] in ("starting", "merging")),
            "merged": self._is_merged(rec, controller),
            "revision": rec["client"].revision,
            **info,
        }

    def _part_edit_refusal(self, controller, what):
        """Enforce effective approval mode, C's ``chat_in_auto``, and managed policy for unattended part edits."""
        policy = self._policy or managed_policy.current()
        approval = clean_options(controller.state.get("options"))["approval"]
        if approval == "READ_ONLY":
            return f"This External conversation is in Read only mode; switch to Auto in Angelo to {what}"
        if policy.require_ask_for_edits or not policy.allow_auto_approval:
            field = "require_ask_for_edits" if policy.require_ask_for_edits else "allow_auto_approval"
            reason = managed_policy.off_reason(
                policy, field,
                f"Organization policy requires human Ask approval for scene edits, so unattended parallel "
                f"part edits are unavailable to {what}",
            )
            return str(reason)
        if approval != "AUTO_BOUNDED" or not grant_authority.chat_in_auto(controller.state.get("id", "")):
            return (f"Parallel part workers require Auto mode in Angelo to {what} (Ask mode restricts automatic "
                    "edits). Switch the External conversation to Auto in Angelo.")
        return None

    def _make_part_record(self, work, key, digest, *, tool, part_id=None, controller=None):
        record = {
            "label": work.client.label,
            "call_id": work.payload["id"],
            "internal_id": None,
            "pending_key": None,
            "tool": tool,
            "part": part_id,
            "digest": digest,
            "controller": controller,
            "fence": None,
            "table": None,
            "moved": False,
            "part_async": True,
            "done": False,
            "response": None,
            "bytes": 0,
            "waiters": [],
            "started": time.monotonic(),
            "finished": None,
        }
        self._remember_direct(key, record)
        return record

    def _park_or_reply(self, work, record, wait):
        self._park_or_reply_direct(work, record, wait)

    def _complete_part_record(self, record, code, message, *, result=None, controller=None, doc_digest=None, roots=None,
                              promote=None):
        response = {
            "code": code,
            "message": message,
            "result": result,
            "document": doc_digest if doc_digest is not None else self._snapshot.get("document"),
            "conversation": controller.state["id"] if controller is not None else None,
            "projection_roots": tuple(roots) if roots is not None else tuple(self.env.private_roots()),
        }
        self._finish_direct_record(record, response, promote=promote)
        main_wake.wake()

    def handle_part_call(self, work, *, key, digest, wait):
        """Main-thread entry for ``angelo_part_*`` lifecycle calls and direct tool calls targeting ``part``."""
        payload = work.payload
        tool = payload["tool"]
        part_id = payload.get("part")
        if tool == "angelo_part_open":
            return self._part_open(work, payload["arguments"], key=key, digest=digest, wait=wait)
        if tool == "angelo_part_list":
            return self._part_list(work, key=key, digest=digest)
        if tool == "angelo_part_close":
            return self._part_close(work, payload["arguments"], key=key, digest=digest)
        if tool == "angelo_part_merge":
            return self._part_merge(work, payload["arguments"], key=key, digest=digest, wait=wait)
        if part_id:
            return self._part_direct(work, part_id, tool, payload["arguments"], key=key, digest=digest, wait=wait)
        return self._reply(work, None, "invalid", f"Unknown part tool {tool!r}")

    def _finish_prepared_merge(self, item):
        """Main-thread stage 2 of ``_part_merge``: commit prepared parts through Controller or guarded double."""
        self._drain_direct_promotions()
        label = item["label"]
        controller = item["controller"]
        record = item["record"]
        records = item["records"]
        validated_merge = item["validated"]
        doc_key = item["doc_key"]
        doc_digest = item["doc_digest"]
        roots = item["roots"]

        def release_merging():
            with self._plock():
                for rec in records:
                    if rec["state"] == "merging":
                        rec["state"] = "ready" if rec["client"].alive() else "ended"

        with self._dlock():
            already_done = bool(record.get("done"))
        if already_done:
            release_merging()
            return
        # Re-verify every targeted part is still registered and reserved in "merging" (not closed/revoked).
        with self._plock():
            bucket = self._parts.get(label)
            items = bucket["items"] if bucket is not None else {}
            still_reserved = all(items.get(rec["part"]) is rec and rec["state"] == "merging" for rec in records)
        if not still_reserved:
            release_merging()
            self._complete_part_record(
                record, "unavailable", "Merge cancelled because one or more parallel parts were closed",
                controller=controller, doc_digest=doc_digest, roots=roots,
            )
            return
        if (controller.document_invalid or getattr(controller, "awaited_file", None) is not None
                or controller.document != self.env.document_key() or self.env.document_key() != doc_key):
            release_merging()
            self._complete_part_record(
                record, "stale", "The open main-scene document changed before the merge ran",
                controller=controller, doc_digest=doc_digest, roots=roots,
            )
            return
        if controller.turn_running() or controller.pending:
            release_merging()
            self._complete_part_record(
                record, "busy", "Another operation started on the main scene before the merge ran",
                controller=controller, doc_digest=doc_digest, roots=roots,
            )
            return

        # Probe every reserved part on the first pass so all live worker leases run concurrently
        # instead of serializing inside the merge verification deadline.
        from . import worker_part_counts
        part_counts = [worker_merge.part_object_count(str(rec["path"])) for rec in records]
        if any(count is worker_part_counts.UNKNOWN for count in part_counts):
            deadline = item.setdefault("count_deadline", time.monotonic() + 5.0)
            if time.monotonic() < deadline:
                with self._plock():
                    self._part_merges.append(item)
                return
            release_merging()
            self._complete_part_record(
                record, "not_applied",
                "Timed out waiting for saved part verification; retry the merge with a new call id",
                controller=controller, doc_digest=doc_digest, roots=roots,
            )
            return

        merge_parts = {rec["number"]: (None, str(rec["path"])) for rec in records}
        names = {rec["number"]: rec["name"] for rec in records}
        layouts = {rec["number"]: rec["client"].layout for rec in records}
        counts = {rec["number"]: _layout_summary(rec["client"].layout)["objects"] for rec in records}
        num_to_part = {rec["number"]: rec["part"] for rec in records}

        merger = getattr(self.env, "merge_parts", None)
        if merger is None:
            # Real Blender path: commit through Controller.request_tool("angelo_workers_merge", ...) so
            # ANGELO_OT_apply_approved_tool ({'UNDO'}), auto_reasons, edit_tool_hold, job_host.guard,
            # checkpoints, recovery_barrier, and again=True / Ask approval cards all run identically!
            try:
                fence = controller.open_external_direct(label)
            except RuntimeError as error:
                release_merging()
                self._complete_part_record(
                    record, "busy", str(error), controller=controller, doc_digest=doc_digest, roots=roots,
                )
                return

            internal_id = f"{trusted_scripts.APP_CALL}{label}/{record['call_id']}"
            pending_key = f"{controller.state['id']}/{internal_id}"
            controller._external_merge = {
                "parts": merge_parts,
                "names": names,
                "layouts": layouts,
                "counts": counts,
                "forbid_scripts": True,
            }

            def cleanup_merge():
                if getattr(controller, "_external_merge", None) is not None:
                    controller._external_merge = None
                release_merging()

            with self._dlock():
                record["fence"] = fence
                record["internal_id"] = internal_id
                record["pending_key"] = pending_key
                record["part_async"] = False
                record["on_cleanup"] = cleanup_merge

            def on_merge_result(raw_result):
                self._run_record_cleanup(record)
                with self._dlock():
                    done_already = bool(record.get("done"))
                if done_already:
                    try:
                        controller.close_external_direct(fence)
                    except Exception:  # noqa: BLE001
                        pass
                    return
                try:
                    controller.close_external_direct(fence)
                except Exception:  # noqa: BLE001
                    pass
                code, message, shown = external_direct.format_result(
                    "angelo_workers_merge", raw_result, controller=controller,
                )
                if code == "ok":
                    for rec in records:
                        rec["merged"] = True
                    if isinstance(shown, dict):
                        for entry in shown.get("merged") or ():
                            if isinstance(entry, dict) and entry.get("worker") in num_to_part:
                                entry["part"] = num_to_part[entry["worker"]]
                    message = f"Merged {len(records)} parallel part(s) into main scene"
                self._complete_part_record(
                    record, code, message, result=shown, controller=controller, doc_digest=doc_digest, roots=roots,
                )

            try:
                controller.request_tool(internal_id, "angelo_workers_merge", validated_merge,
                                        on_merge_result, request_fence=fence)
            except Exception as error:  # noqa: BLE001
                on_merge_result({"error": str(error), "error_code": "UNSUPPORTED", "scene_changed": False})
            return

        # Host test-double path: enforce every main-thread guard before calling env.merge_parts.
        try:
            refused = self._part_edit_refusal(controller, "merge parts into the main scene")
            if refused is not None:
                release_merging()
                self._complete_part_record(
                    record, "refused", refused, controller=controller, doc_digest=doc_digest, roots=roots,
                )
                return
            if edit_tool_hold.running():
                release_merging()
                self._complete_part_record(
                    record, "busy", "Wait for the active interactive edit tool in Angelo to finish before merging",
                    controller=controller, doc_digest=doc_digest, roots=roots,
                )
                return
            try:
                job_host.guard("angelo_workers_merge", validated_merge)
            except job_host.JobBusyError as error:
                release_merging()
                self._complete_part_record(
                    record, "busy", str(error), controller=controller, doc_digest=doc_digest, roots=roots,
                )
                return
            staging = getattr(native_programs, "runtime_is_staging", native_programs.has_active_programs)
            try:
                is_staging = bool(staging())
            except ImportError:
                is_staging = False
            if is_staging:
                release_merging()
                self._complete_part_record(
                    record, "busy", "A staged program is in progress; finish or stop it before merging parts",
                    controller=controller, doc_digest=doc_digest, roots=roots,
                )
                return
            external_direct.prepare_controller_recovery(controller)
            if hasattr(controller, "recovery_barrier"):
                try:
                    controller.recovery_barrier.check("angelo_workers_merge", validated_merge)
                except Exception as error:  # noqa: BLE001
                    release_merging()
                    self._complete_part_record(
                        record, "refused", str(error), controller=controller, doc_digest=doc_digest, roots=roots,
                    )
                    return
            # Always capture a fresh pre-merge checkpoint when a factory is configured; abort on failure.
            if hasattr(controller, "ensure_request_checkpoint") and getattr(controller, "checkpoint_factory", None):
                controller.request_checkpoint = None
                try:
                    captured = controller.ensure_request_checkpoint()
                except Exception as error:  # noqa: BLE001
                    release_merging()
                    self._complete_part_record(
                        record, "not_applied",
                        f"Could not capture pre-merge checkpoint ({error}); nothing was merged",
                        result={"error": str(error), "scene_changed": False},
                        controller=controller, doc_digest=doc_digest, roots=roots,
                    )
                    return
                if not captured:
                    release_merging()
                    self._complete_part_record(
                        record, "not_applied",
                        "Could not capture pre-merge checkpoint; nothing was merged",
                        result={"error": "Checkpoint capture returned no snapshot", "scene_changed": False},
                        controller=controller, doc_digest=doc_digest, roots=roots,
                    )
                    return
            result = merger(controller, validated_merge, merge_parts, lambda n: names.get(n, f"Part {n}"), layouts)
        except Exception as error:  # noqa: BLE001
            release_merging()
            partial = bool(getattr(error, "partial_changes_possible", False))
            code = getattr(error, "code", None)
            cli_code = {"VALIDATION": "invalid", "STALE_CONTEXT": "stale",
                        "LIMIT_EXCEEDED": "refused"}.get(code, "tool_failed" if partial else "not_applied")
            err_result = {"error": str(error), "scene_changed": partial}
            if partial:
                err_result["partial_changes_possible"] = True
                if hasattr(controller, "recovery_barrier"):
                    try:
                        controller.recovery_barrier.refused("angelo_workers_merge", validated_merge, err_result)
                    except Exception:  # noqa: BLE001
                        pass
            self._complete_part_record(
                record, cli_code, str(error), result=err_result,
                controller=controller, doc_digest=doc_digest, roots=roots,
            )
            return

        release_merging()
        for rec in records:
            rec["merged"] = True
        if isinstance(result, dict):
            for entry in result.get("merged") or ():
                if isinstance(entry, dict) and entry.get("worker") in num_to_part:
                    entry["part"] = num_to_part[entry["worker"]]
        self._complete_part_record(
            record, "ok", f"Merged {len(records)} parallel part(s) into main scene",
            result=result, controller=controller, doc_digest=doc_digest, roots=roots,
        )
