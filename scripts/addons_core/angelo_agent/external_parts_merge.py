# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stage-1 part merge preparation and pump/revocation/shutdown lifecycle mixin for ``external_parts.PartChannels``.

Stage 2 (``PartChannels._finish_prepared_merge``) stays defined directly on ``PartChannels`` in
``external_parts.py`` where ``test_native_edit_tool_paths`` pins its main-thread edit-tool gate.
No ``bpy`` at import.
"""

from concurrent.futures import ThreadPoolExecutor
import threading
import time

from . import main_wake, managed_policy, worker_merge
from .chat_settings import clean_options
from .external_parts_fs import _convert_placements

STOP_JOIN_SECONDS = 6.0


class _PartMergeMixin:
    """Mixed into ``PartChannels``: off-thread merge save preparation, merge pump, revoke, and close."""

    def _part_merge(self, work, arguments, *, key, digest, wait):
        """Reserve finished parallel parts, flush saves off-thread, then commit through guarded Undo path."""
        label = work.client.label
        raw_parts = arguments.get("parts")
        if not isinstance(raw_parts, list) or not 1 <= len(raw_parts) <= 16:
            return self._reply(work, None, "invalid", "Provide 1-16 parts to merge")

        controller = self.conversation(label, create=True)
        self._owned.setdefault(label, set()).add(controller.state["id"])

        if controller.turn_running() or controller.pending:
            return self._reply(work, controller, "busy",
                               "Wait for the current turn or direct tool call on the main scene to finish before merging")
        if (controller.document_invalid or getattr(controller, "awaited_file", None) is not None
                or controller.document != self.env.document_key()):
            return self._reply(work, controller, "stale",
                               "The open main-scene document changed; inspect the scene before merging parts")

        policy = self._policy or managed_policy.current()
        approval = clean_options(controller.state.get("options"))["approval"]
        if approval == "READ_ONLY":
            return self._reply(work, controller, "refused",
                               "This External conversation is in Read only mode; switch to Auto in Angelo to merge parts")

        # When running with a host test double (no real Blender approval card UI), refuse non-Auto / again up front.
        uses_test_double = getattr(self.env, "merge_parts", None) is not None
        if uses_test_double:
            refused = self._part_edit_refusal(controller, "merge parts into the main scene")
            if refused is not None:
                return self._reply(work, controller, "refused", refused)

        doc_key = self.env.document_key()
        records, parsed_entries = [], []
        seen = set()
        with self._plock():
            bucket = self._app_parts_locked(label)
            for entry in raw_parts:
                if not isinstance(entry, dict) or not isinstance(entry.get("part"), str):
                    return self._reply(work, controller, "invalid", "Each entry must be {part, placements?, again?}")
                extra = set(entry) - {"part", "placements", "again"}
                if extra:
                    return self._reply(work, controller, "invalid",
                                       f"Unknown part merge key(s): {', '.join(sorted(extra))}")
                part_id = entry["part"]
                if part_id in seen:
                    return self._reply(work, controller, "invalid",
                                       f"Part {part_id!r} listed twice; combine its placements")
                seen.add(part_id)
                rec = bucket["items"].get(part_id)
                if rec is None:
                    return self._reply(work, controller, "invalid", f"No open parallel part named {part_id!r}")
                if rec["state"] != "ready":
                    return self._reply(work, controller, "busy",
                                       f"Parallel part {part_id} is not ready ({rec['state']})")
                if not rec["client"].alive():
                    rec["state"] = "ended"
                    return self._reply(work, controller, "unavailable",
                                       f"Parallel part {part_id} is no longer running")
                if rec["in_flight"] > 0 or rec["client"].busy:
                    return self._reply(work, controller, "busy",
                                       f"Parallel part {part_id} still has a tool running")
                if rec["document_key"] != doc_key:
                    return self._reply(work, controller, "stale",
                                       f"Parallel part {part_id} was opened for an earlier document")
                if "again" in entry and type(entry["again"]) is not bool:
                    return self._reply(work, controller, "invalid", "again must be a boolean")
                again = bool(entry.get("again", False))
                merged_before = self._is_merged(rec, controller)
                if merged_before and not again:
                    return self._reply(work, controller, "refused",
                                       f"Part {part_id} was already merged; pass again=true to place another copy")
                if merged_before and again and uses_test_double:
                    return self._reply(
                        work, controller, "refused",
                        f"Placing another copy of already-merged part {part_id} (again=true) requires human "
                        "approval in Angelo",
                    )
                try:
                    placements = _convert_placements(entry.get("placements"), rec["client"].layout)
                except ValueError as error:
                    return self._reply(work, controller, "invalid", str(error))
                records.append(rec)
                parsed_entries.append((rec, placements, again))

            # Validate canonical merge arguments before reserving parts.
            try:
                validated_merge = worker_merge.validate({
                    "parts": [{"worker": rec["number"], "placements": placements, "again": again}
                              for rec, placements, again in parsed_entries],
                })
            except ValueError as error:
                return self._reply(work, controller, "invalid", str(error))

            # Reserve every target part into "merging" atomically so no concurrent _part_direct or _part_merge races.
            for rec in records:
                rec["state"] = "merging"

        record = self._make_part_record(work, key, digest, tool="angelo_part_merge", controller=controller)
        doc_digest = self._snapshot.get("document")
        roots = tuple(self.env.private_roots())

        def release_merging():
            with self._plock():
                for rec in records:
                    if rec["state"] == "merging":
                        rec["state"] = "ready" if rec["client"].alive() else "ended"

        def _save_one(rec):
            if not rec["client"].alive():
                raise RuntimeError(f"Parallel part {rec['part']} ended before saving")
            rec["client"].save(if_dirty=True)
            if not rec["path"].is_file():
                raise ValueError(f"Part {rec['part']} has no saved file yet")

        def prepare_saves():
            try:
                if len(records) <= 1:
                    for rec in records:
                        _save_one(rec)
                else:
                    with ThreadPoolExecutor(max_workers=len(records)) as pool:
                        futures = [pool.submit(_save_one, rec) for rec in records]
                        first_error = None
                        for fut in futures:
                            try:
                                fut.result()
                            except Exception as error:  # noqa: BLE001 - drain every save thread before reporting.
                                if first_error is None:
                                    first_error = error
                        if first_error is not None:
                            raise first_error
            except ValueError as error:
                release_merging()
                self._complete_part_record(
                    record, "invalid", str(error), controller=controller, doc_digest=doc_digest, roots=roots,
                )
                return
            except Exception as error:  # noqa: BLE001
                release_merging()
                self._complete_part_record(
                    record, "unavailable", f"Could not save parallel part before merging: {error}",
                    controller=controller, doc_digest=doc_digest, roots=roots,
                )
                return

            with self._dlock():
                rec_done = bool(record.get("done"))
            with self._plock():
                cancelled = rec_done or any(rec["state"] != "merging" for rec in records)
                if not cancelled:
                    merges = getattr(self, "_part_merges", None)
                    if merges is None:
                        merges = self._part_merges = []
                    merges.append({
                        "label": label,
                        "controller": controller,
                        "record": record,
                        "records": records,
                        "validated": validated_merge,
                        "doc_key": doc_key,
                        "doc_digest": doc_digest,
                        "roots": roots,
                    })
            if cancelled:
                release_merging()
                self._complete_part_record(
                    record, "unavailable", "Merge cancelled because a part or app connection closed",
                    controller=controller, doc_digest=doc_digest, roots=roots,
                )
                return
            main_wake.wake()

        self._park_or_reply(work, record, wait)
        threading.Thread(target=prepare_saves, daemon=True, name="AngeloPartMergePrep").start()

    def pump_parts(self):
        """Main-thread tick: finish any off-thread prepared merges queued for main-thread commit."""
        with self._plock():
            merges = getattr(self, "_part_merges", None)
            if not merges:
                return
            ready, merges[:] = list(merges), []
        for item in ready:
            try:
                self._finish_prepared_merge(item)
            except Exception as error:  # noqa: BLE001 - isolate per-merge failures so later merges never hang.
                with self._plock():
                    for rec in item.get("records") or ():
                        if rec.get("state") == "merging":
                            rec["state"] = "ready" if rec["client"].alive() else "ended"
                ctrl = item.get("controller")
                if ctrl is not None and getattr(ctrl, "_external_merge", None) is not None:
                    ctrl._external_merge = None
                self._complete_part_record(
                    item["record"], "unavailable", f"Parallel merge failed unexpectedly: {error}",
                    result={"error": str(error), "scene_changed": False},
                    controller=ctrl, doc_digest=item.get("doc_digest"), roots=item.get("roots"),
                )

    def revoke_parts(self, label, why, *, looking=False):
        """Stop and remove all open parallel parts for ``label`` on disconnect, stop, or policy narrowing."""
        with self._plock():
            bucket = self._parts.pop(label, None)
            recs = list(bucket["items"].values()) if bucket else []
            if bucket:
                bucket["items"].clear()
            merges = getattr(self, "_part_merges", None)
            if merges:
                dropped = [m for m in merges if m["label"] == label]
                merges[:] = [m for m in merges if m["label"] != label]
            else:
                dropped = []
        for rec in recs:
            self._stop_part_record(rec)
        for item in dropped:
            self._complete_part_record(
                item["record"], "refused" if looking else "unavailable", why,
                result={"tool": "angelo_part_merge", "revoked": True},
                controller=item["controller"], doc_digest=item["doc_digest"], roots=item["roots"],
            )

    def close_parts(self, why, *, wait=False):
        """Stop all open parallel parts when local CLI access shuts down. Reaping runs asynchronously on daemon
        threads so turning off external access never stalls Blender's UI thread; pass ``wait=True`` in tests."""
        with self._plock():
            labels = list(self._parts)
        for label in labels:
            self.revoke_parts(label, why, looking=False)
        with self._plock():
            self._parts.clear()
        if wait:
            deadline = time.monotonic() + STOP_JOIN_SECONDS
            for thread in list(getattr(self, "_part_stop_threads", ())):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if thread.is_alive():
                    thread.join(timeout=remaining)
            if hasattr(self, "_part_stop_threads"):
                self._part_stop_threads[:] = [t for t in self._part_stop_threads if t.is_alive()]
