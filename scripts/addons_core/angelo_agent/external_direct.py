# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main thread: direct typed tool calls from connected MCP apps and the angelo CLI (2.4.0).

Mixed into ``external_host.ExternalHost`` alongside ``external_agent.AgentChannels``. Each direct
call runs through ``Controller.request_tool`` under a fenced host request (``open_external_direct``),
with zero inner LLM provider:

* Approvals, script review, Undo, checkpoints, invocation journaling and confinement are
  ``Controller``'s own, unchanged.
* Every direct call carries ``trusted_scripts.APP_CALL`` in its internal call id, so
  ``angelo_execute_python`` from an external app never silently inherits standing script consent
  granted to Angelo's built-in agent; it always asks for exact-code human review in Angelo.
* Short scene identifiers (``o<n>`` handles, shortened revisions, inferred handle/revision bindings)
  work per conversation via ``identifiers.IdentifierTable`` while full ``scn:...`` handles are still
  accepted untouched. Observed revisions are promoted only after the socket response is delivered.
* Document switches auto-rotate read calls (inheriting context folders read-only) and refuse
  mutating calls with ``stale`` until the external agent inspects the new scene.
* Mutual exclusion prevents direct calls and ``angelo_send`` turns from mutating the same scene
  concurrently; parallel edits use isolated ``--background`` workers (``external_parts``).
* Both main-scene calls and parallel part calls share one ``(label, call_id)`` idempotency ledger
  and byte-bounded receipt cache so long-poll retries join or replay the original operation.

No ``bpy`` at import; all host methods run on Blender's main thread.
"""

import time

from . import attachment_file, context_folder_host, identifiers, script_store, tool_specs, trusted_scripts
from .chat_settings import clean_options
from .claude_direct_schema import typed_arguments
from .external_clients import DIRECT_READ_TOOLS, DIRECT_TOOLS
from .external_direct_delivery import (  # noqa: F401 - re-exported for callers/tests.
    CALLS_KEPT,
    EVICTED_KEPT,
    MAX_CACHE_BYTES,
    _DirectDeliveryMixin,
)
from .external_direct_format import (  # noqa: F401 - re-exported for callers/tests.
    IMAGE_TYPES,
    MAX_TOTAL_IMAGE_BYTES,
    VISUAL_TOOLS,
    _ERROR_CODES,
    _approval_state,
    _estimate_bytes,
    _is_committing,
    _strip_paths,
    exact_schema_for,
    extract_images,
    format_result,
    observe_direct,
    prepare_controller_recovery,
    prepare_observation,
)
from .external_requests import _digest
from .external_settings import WAITS_FOR_PERSON, record_end  # noqa: F401


class DirectChannels(_DirectDeliveryMixin):
    """Mixed into ``ExternalHost``: direct typed-tool execution on the main thread."""

    def _direct_table(self, controller):
        chat_id = controller.state["id"]
        table = self._direct_tables.get(chat_id)
        if table is None:
            table = self._direct_tables[chat_id] = identifiers.IdentifierTable(chat_id)
        return table

    def _move_direct(self, label, old):
        """Rotate an invalidated External conversation to the open document, inheriting context folders read-only."""
        from . import external_agent
        approval = clean_options(old.state.get("options"))["approval"]
        record_end(self.env.state_directory(), label, old.state)
        self._direct_tables.pop(old.state["id"], None)
        identity = self.create_conversation(label, previous=old.state["id"], approval=approval)
        new_controller = self.conversation(label, create=False)
        try:
            context_folder_host.inherit(old, new_controller)
        except Exception:  # noqa: BLE001 - inheriting folders never breaks conversation rotation.
            pass
        self._owned.setdefault(label, set()).add(identity)
        external_agent._end_page(old.state["id"], "Angelo moved to another file")
        return new_controller

    def has_active_direct_read(self, controller):
        """True when ``controller`` is busy solely with an in-flight read-only direct call."""
        if not getattr(controller, "_external_direct", False):
            return False
        with self._dlock():
            active = [rec for rec in self._direct_calls.values()
                      if not rec.get("done") and rec.get("controller") is controller]
        return bool(active) and all(not rec.get("part") and rec["tool"] in DIRECT_READ_TOOLS for rec in active)

    def handle_call(self, work):
        """Main-thread handler for ``Work('call', ...)`` (both main-scene and parallel-part calls)."""
        self._drain_direct_promotions()
        payload = work.payload
        tool = payload["tool"]
        part = payload.get("part")
        label, call_id = work.client.label, payload["id"]
        arguments, wait = payload["arguments"], float(payload.get("wait") or 0.0)
        key = self._record_key(label, call_id)
        digest = _digest({"tool": tool, "part": part, "arguments": arguments})

        # Unified idempotent replay / join on the same (label, call_id) BEFORE part or main-scene routing.
        with self._dlock():
            evicted = key in self._direct_evicted
            existing = None if evicted else self._direct_calls.get(key)
            if existing is not None:
                if existing["digest"] != digest:
                    mismatch_ctrl = existing.get("controller")
                    existing_action = ("mismatch", mismatch_ctrl)
                elif existing["done"]:
                    existing_action = ("done", existing)
                elif wait > 0:
                    existing["waiters"].append((work, time.monotonic() + wait))
                    existing_action = ("parked", None)
                else:
                    existing_action = ("pending", existing)
            else:
                existing_action = None
        if evicted:
            return self._reply(work, None, "invalid",
                               "That call id already completed and its result was evicted; use a new call id")
        if existing_action is not None:
            kind, value = existing_action
            if kind == "mismatch":
                return self._reply(work, value, "invalid",
                                   "A call id cannot be reused with different tool, part, or arguments")
            if kind == "done":
                prepared = self._prepare_delivery_response(value)
                if prepared is not None:
                    work.complete(prepared)
                return
            if kind == "parked":
                return
            return self._pending_reply(work, value)

        if part or tool.startswith("angelo_part_"):
            handler = getattr(self, "handle_part_call", None)
            if handler is None:
                return self._reply(work, None, "refused", "Parallel part workers are not available in this build")
            return handler(work, key=key, digest=digest, wait=wait)

        if tool not in DIRECT_TOOLS:
            return self._reply(work, None, "refused", f"Tool {tool!r} is not available to external apps")

        controller = self.conversation(label, create=True)
        self._owned.setdefault(label, set()).add(controller.state["id"])

        # Mutual exclusion FIRST (before rotating on document switch, so a mid-turn scene switch never rotates mid-turn).
        if controller.turn_running() or controller.pending:
            if getattr(controller, "_external_direct", False):
                return self._reply(work, controller, "busy",
                                   "Another direct tool call is still running on this scene; wait for it to finish")
            return self._reply(work, controller, "busy",
                               "Angelo's agent is currently running a turn on this conversation; wait for it to "
                               "finish or stop it (angelo_stop) before calling direct tools")

        # Document-change safety: reads auto-rotate (inheriting context folders read-only); edits fail stale first.
        moved = False
        is_ro_prog = False
        if tool == "angelo_scene_program":
            from .agent_catalog_ux import is_read_only_program
            is_ro_prog = is_read_only_program(arguments)
        if (controller.document_invalid or getattr(controller, "awaited_file", None) is not None
                or controller.document != self.env.document_key()):
            if tool not in DIRECT_READ_TOOLS and not is_ro_prog:
                return self._reply(
                    work, controller, "stale",
                    "The open document changed since your last read; call a read tool (such as angelo_inspect_scene "
                    "or angelo_scene) on the new scene before editing",
                    result={"document_changed": True, "tool": tool},
                )
            controller = self._move_direct(label, controller)
            moved = True

        table = self._direct_table(controller)
        from .refusal_codes import RefusalError
        prepare_controller_recovery(controller)
        try:
            coerced = typed_arguments(tool, arguments)
            if hasattr(controller, "recovery_barrier"):
                controller.recovery_barrier.check(tool, coerced)
            patched = script_store.expand(controller, tool, coerced)
            expanded = identifiers.expand_call(tool, patched, table)
            if hasattr(controller, "recovery_barrier"):
                controller.recovery_barrier.check(tool, expanded)
            validated = tool_specs.validate_call(tool, expanded)
        except RefusalError as error:
            code = _ERROR_CODES.get(error.code, "refused")
            details = {"tool": tool, "error": str(error), "error_code": error.code}
            if isinstance(getattr(error, "details", None), dict):
                details.update(error.details)
            if error.code == "VALIDATION":
                schema = exact_schema_for(tool, arguments=arguments, error_message=str(error))
                if schema is not None:
                    details["exact_schema"] = schema
                try:
                    from .agent_catalog_ux import build_recovery_hint
                    hint = build_recovery_hint(tool, arguments, str(error))
                    if hint:
                        details["recovery_hint"] = hint
                except Exception:  # noqa: BLE001
                    pass
            return self._reply(work, controller, code, str(error), result=details)
        except ValueError as error:
            details = {"tool": tool, "error": str(error)}
            schema = exact_schema_for(tool, arguments=arguments, error_message=str(error))
            if schema is not None:
                details["exact_schema"] = schema
            try:
                from .agent_catalog_ux import build_recovery_hint
                hint = build_recovery_hint(tool, arguments, str(error))
                if hint:
                    details["recovery_hint"] = hint
            except Exception:  # noqa: BLE001
                pass
            return self._reply(work, controller, "invalid", str(error), result=details)

        # Up-front check for external chat reference-id imports on angelo_attachment_file.
        if tool == attachment_file.TOOL and "reference" in validated:
            refusal = attachment_file._up_front(controller, validated["reference"])
            if refusal is not None:
                return self._reply(work, controller, "refused", refusal["error"], result=refusal)

        try:
            fence = controller.open_external_direct(label)
        except RuntimeError as error:
            return self._reply(work, controller, "busy", str(error))

        # Tag with APP_CALL ("external-call/") so trusted_scripts.app_supplied(call) is True:
        # an external app's direct Python never inherits standing script consent granted to Angelo's agent.
        internal_id = f"{trusted_scripts.APP_CALL}{label}/{call_id}"
        pending_key = f"{controller.state['id']}/{internal_id}"
        record = {
            "label": label,
            "call_id": call_id,
            "internal_id": internal_id,
            "pending_key": pending_key,
            "tool": tool,
            "part": None,
            "digest": digest,
            "controller": controller,
            "fence": fence,
            "table": table,
            "moved": moved,
            "done": False,
            "response": None,
            "bytes": 0,
            "waiters": [],
            "started": time.monotonic(),
            "finished": None,
        }
        self._remember_direct(key, record)

        def on_result(raw_result):
            with self._dlock():
                already_done = bool(record.get("done"))
            if already_done:
                # If revoke_direct left the fence open for a committing call, close it once commit completes.
                try:
                    controller.close_external_direct(fence)
                except Exception:  # noqa: BLE001
                    pass
                return
            credit_read = getattr(controller, "_pending_direct_read_credit", None)
            if hasattr(controller, "_pending_direct_read_credit"):
                controller._pending_direct_read_credit = None
            try:
                controller.close_external_direct(fence)
            except Exception:  # noqa: BLE001 - never leave waiters hanging if close fails.
                pass
            code, message, shown, promote = format_result(
                tool, raw_result, table=table, controller=controller, moved=moved, defer_observe=True,
            )
            # Only credit a read and advance recovery_barrier.step() AFTER the response is actually delivered
            # to the caller (via the socket delivery hook, or synchronously in non-socket RequestService calls).
            fallback_step = (credit_read is None and tool in DIRECT_READ_TOOLS
                             and hasattr(controller, "recovery_barrier"))
            annotate_fn = getattr(credit_read, "annotate", None) if credit_read is not None else None
            if annotate_fn is not None and hasattr(credit_read, "annotate_with_status"):
                annotate_fn.with_status = credit_read.annotate_with_status
            if promote is not None or credit_read is not None or fallback_step:
                stepped = [False]

                def deliver_hook(was_complete=None):
                    if promote is not None:
                        promote()
                    if credit_read is not None:
                        credit_read(was_complete)
                    elif fallback_step and not stepped[0]:
                        stepped[0] = True
                        controller.recovery_barrier.step()
                deliver_hook.takes_complete_flag = True
                deliver_hook.get_retained_bytes = (
                    (lambda cr=credit_read: int(getattr(cr, "retained_bytes", 0) or 0))
                    if credit_read is not None else (lambda: 0)
                )
            else:
                deliver_hook = None
            response = {
                "code": code,
                "message": message,
                "result": shown,
                "document": self._snapshot.get("document"),
                "conversation": controller.state["id"],
                "projection_roots": tuple(self.env.private_roots()),
            }
            self._finish_direct_record(record, response, promote=deliver_hook, annotate=annotate_fn)

        try:
            controller.request_tool(internal_id, tool, validated, on_result, request_fence=fence)
        except Exception as error:  # noqa: BLE001
            on_result({"error": str(error), "error_code": "UNSUPPORTED", "scene_changed": False})

        self._park_or_reply_direct(work, record, wait)

    def pump_direct(self):
        """Main-thread tick: apply delivered promotions, wake timed-out waiters and clean up orphaned direct calls."""
        self._drain_direct_promotions()
        now = time.monotonic()
        with self._dlock():
            records = list(self._direct_calls.values())
        for record in records:
            with self._dlock():
                done = bool(record.get("done"))
                has_waiters = bool(record.get("waiters"))
            if done:
                if has_waiters:
                    self._complete_waiters(record)
                continue
            controller = record.get("controller")
            pending_key = record.get("pending_key")
            is_part_async = record.get("part_async", False)
            if (not is_part_async and controller is not None and pending_key is not None
                    and pending_key not in controller.pending and record.get("internal_id") not in controller.pending
                    and pending_key not in (getattr(controller, "_folder_admissions", None) or ())):
                # Safety net if the controller ended or cleared pending without firing the callback.
                self._run_record_cleanup(record)
                try:
                    controller.close_external_direct(record["fence"])
                except Exception:  # noqa: BLE001
                    pass
                response = {
                    "code": "not_applied",
                    "message": f"{record['tool']} ended before returning a result",
                    "result": {"tool": record["tool"], "scene_changed": False},
                    "document": self._snapshot.get("document"),
                    "conversation": controller.state["id"],
                    "projection_roots": tuple(self.env.private_roots()),
                }
                self._finish_direct_record(record, response)
                continue
            expired = []
            with self._dlock():
                if record.get("done"):
                    continue
                remaining = []
                for work, deadline in record["waiters"]:
                    if work.response is not None:
                        continue
                    if now >= deadline:
                        expired.append(work)
                    else:
                        remaining.append((work, deadline))
                record["waiters"] = remaining
            for work in expired:
                self._pending_reply(work, record)

    def revoke_direct(self, label, why, *, looking=False):
        """End in-flight direct calls and waiters for ``label`` on disconnect, stop, or policy narrowing."""
        with self._dlock():
            items = list(self._direct_calls.items())
        for key, record in items:
            if record["label"] != label:
                continue
            if looking and not record.get("part") and (
                    record["tool"] in DIRECT_READ_TOOLS or record["tool"] == "angelo_part_list"):
                continue
            with self._dlock():
                is_done = bool(record.get("done"))
            if not is_done:
                controller = record.get("controller")
                committing = (controller is not None and record.get("fence") is not None
                              and _is_committing(controller, record.get("pending_key"), record.get("internal_id")))
                if not committing:
                    self._run_record_cleanup(record)
                    if controller is not None and record.get("fence") is not None:
                        try:
                            controller.close_external_direct(record["fence"])
                        except Exception:  # noqa: BLE001
                            pass
                response = {
                    "code": "refused" if looking else "unavailable",
                    "message": why,
                    "result": {"tool": record["tool"], "revoked": True},
                    "document": self._snapshot.get("document"),
                    "conversation": controller.state["id"] if controller is not None else None,
                    "projection_roots": tuple(self.env.private_roots()),
                }
                self._finish_direct_record(record, response)
            if not looking:
                self._evict_key(key)
        if not looking:
            for controller in list(self.env.controllers().values()):
                if getattr(controller, "external_client", "") == label:
                    self._direct_tables.pop(controller.state["id"], None)

    def close_direct(self, why):
        """End all in-flight direct calls when local CLI access shuts down."""
        with self._dlock():
            labels = list({record["label"] for record in self._direct_calls.values()})
        for label in labels:
            self.revoke_direct(label, why, looking=False)
        with self._dlock():
            self._direct_calls.clear()
            self._direct_cache_bytes = 0
            self._direct_evicted.clear()
        self._direct_tables.clear()
