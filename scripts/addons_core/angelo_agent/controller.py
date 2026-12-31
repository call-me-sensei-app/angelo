# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Provider-independent sessions and an explicit, main-thread tool approval gate."""

import json
import hashlib
import math
import queue
import threading
import time
import uuid
import dataclasses
from pathlib import Path

from .runtime_bindings import retire_connection as retire_codex_runtimes  # Worker children end too.
from .provider_registry import STANDING_CONSENT, USAGE_SEPARATOR, billing_kind, billing_label, is_endpoint, is_team, runtime_kind
from .owned_values import owned
from .sessions import SessionStore
from .studio_spec import STUDIO_NAMES
from .flow_tool_spec import FLOW_NAMES, FLOW_USAGE
from .studio_agent import StudioPending
from .tool_specs import ASKS_THOUGH_READ_ONLY, READ_ONLY_TOOLS, FILE_TOOLS, RIG_IMAGE_TOOLS, validate_call
from .chat_settings import clean_options, request_effort, selected_model, stored_options
from . import chat_workspace, markup_store
from .references import ReferenceStore
from .files import FileWorkspace
from .checkpoints import CheckpointStore
from .checkpoint_policy import CheckpointPolicyStore, DEFAULT_POLICY, capture_scope, requires_capture
from .routing import RuntimeContext, MODES, TOOLSET_VERSION, context_key, handoff, route_key, shared_context
from . import grant_guard as _grant_guard, owned_paths, request_submissions, activity_rows, approval_wait, claude_direct, codex_opening, live_progress, model_profiles, pending_delivery, plan_progress, pump_guard, reply_overlay
from . import agent_catalog_ux, auto_reasons, call_ended, call_status, coach_controls, project_folder, review_again, chat_changes, document_scene, event_queue, goal_loop, merge_framing, message_end, message_time, render_extensions, request_rows, script_overlay, turn_context_delta, worker_news, worker_resume, stopped_request
from .plan_schema import PlanRejected, deferred_schemas
from .protocol import RpcError
from .providers import CLAUDE_PLAN_REJECTIONS, CodexProvider, ClaudeProvider, provider_type
from . import approval_note, attachment_file, attachment_folder, context_folder_host, file_tool_text, context_folder_write, context_ledger, crash_resume, context_rebase, display_text, identifiers, ledger_events, model_routing, project_rules, runtime_prewarm, script_errors, team_usage_reports, turn_end, ui_text, write_turn
from .runtime_environment import PROMPT_CACHE_TTLS
from .telemetry import RequestMetrics, TelemetryStore, cache_gap, scene_outcome_evidence
from .fallback_categories import fallback_categories
from .failure_codes import failure_code
from .refusal_codes import RefusalError, error_result, refusal_code
from .request_recovery import RecoveryBarrier, recovery_value as _recovery_value
from .recovery_evidence import collect as collect_recovery_evidence
from .program_context import (MAX_CONTEXT_REBINDS, MAX_STAGING_RESTARTS, PLAYBACK_WAIT_NOTE, ProgramFrameChanged, changed_message,
                              refusal_message)
from .program_jobs import ProgramError, native_preparation_error_result as _preparation_error_result
from . import deferred_stage_cleanup, stage_recheck
from .invocations import check_invocation, InvocationGuardError
from .tool_deadlines import expired, started as started_call, tool_seconds
from .approval_review import prepare_review, clear_review
from .request_fences import DeliveryOwner, RequestFence
from . import guard_work, script_store  # Scripts by id: resolve_call builds a patch's code; angelo_script reads one.
from .pending_delivery import ToolCall
from .tool_finalization import (DISPLAY_EVENTS, complete_result, journal_tool, on_turn_start, save_if_owed,
                                save_observed_state, save_or_owe_if_leased, serialization_failure)
from .memory_projects import admit_restore_scope, bind_saved_memory, confirm_rebind_memory, rebind_review
from . import chat_pending, steering, steering_delivery, task_memory, program_completion, program_camera, usage_meter, merge_hold, edit_tool_hold, recovery_reads, stale_binding, unsent_loss, thread_start
from .controller_external import ExternalRequests, bound_target
from .trusted_scripts import TrustedScripts
from .worker_routing import SealedFiles
from .transcript_rows import TranscriptRows
from .controller_choice import ConnectionChoice
from .program_commit_controller import (ProgramCommitController, NativePreparation,
                                        CONTEXT_BOUND_PROGRAMS, _preparation_outcome)


from .tool_pump import ToolDispatchBudget, pump_controller_tools  # noqa: E402,F401 - their home (the tool step).


class Controller(TranscriptRows, ConnectionChoice, TrustedScripts, ProgramCommitController, ExternalRequests, SealedFiles, chat_workspace.ChatWorkspace):
    def __init__(self, directory, settings=None, session_id=None):
        self.store = getattr(self, "store_type", SessionStore)(directory, session_id)  # worker_journal_owner's.
        self.state = self.store.load()
        chat_workspace.attach(self, directory)   # The provider programs' folder and this chat's own (chat_workspace).
        self.settings = settings or {}
        self._api_key = ""
        self.provider = None
        self.document = None
        self.document_invalid, self.awaited_file = False, None   # document_identity
        self.status = "Disconnected"
        self.busy = False
        self.version = 0
        self.events = queue.Queue(maxsize=4096)
        self.tools = queue.Queue(maxsize=32)
        self.pending = {}
        self._folder_admissions = {}
        self._folder_calls_held_at = None
        self.reviewed_calls = set()
        self._script_consent = None
        self.lock = threading.RLock()
        self._items = {}
        self._activities = {m.get("call_id"): i for i, m in enumerate(self.state["messages"]) if m.get("role") == "activity"}
        self.store.seal(len(self.state["messages"]))  # Loaded rows belong to finished requests.
        self._last_save = 0
        self.persistence_warning = ""
        self._project_owner = object()
        self._closing = False
        self._epoch = 0
        self._request_generation = 0
        self.recovery_barrier = RecoveryBarrier(recovery_reads.namer(self), recovery_reads.restorable(self))  # As named.
        self._initial_recovery_evidence = {}
        self._runtime_context = None
        # The runtime started while the next message is written (runtime_prewarm.Prewarm), until sent or released.
        self.prewarmed = None
        self._worker = None
        self._next_binding = None
        self._route_models = {}
        self.delegation_resolver = None
        self.delegate_jobs, self.media_jobs = {}, {}   # Collaborators and folder reads (context_folder); media.
        self.remote_captures, self.remote_executor = {}, None  # A worker Blender's chat (worker_routing).
        self.executing_call = None
        self.native_jobs = {}
        self._native_cleanup = []
        self._native_preview_cards = {}
        self._delegations_this_turn = 0
        self.delegation_timeout = 120
        self.collaborators, self.rules = [], ""   # rules: the person's standing rules (project_rules.model_block)
        self._turn_collaborators, self._turn_rules = [], ""
        self._turn_history = None
        # The user's own text, for the continuation observation's named objects.
        self._turn_message = ""
        # Provider workers' requests for a bounded continuation observation.
        self._observation_requests = []
        # First transcript row of plan results no native session has seen.
        self._native_unsynced_from = None
        # This turn's context blocks (context_ledger), committed once the
        # provider accepted the message, and the prompt sizes it measured.
        self._pending_ledger = None
        self._accepted_ledger = None
        self._turn_delivered = False
        self._turn_round_inputs = []
        self._turn_compacted, self._turn_context_facts = False, {}  # Facts: ledger_events.record_fact.
        # The short-identifier table of the native context this turn talks to
        # (identifiers), or None: Codex, or a context whose table is gone.
        self._identifiers, self._identifiers_route = None, None
        # Context rebase threshold in measured prompt tokens; 0 is off (the
        # default). Set from the add-on preference by the host UI.
        self.context_rebase_tokens = 0
        # Adaptive per-turn reasoning effort (None: follow v2.3.0 default-ON / ANGELO_ADAPTIVE_EFFORT).
        self.adaptive_effort, self._last_effort_classification = None, None
        # What kind of work this chat is (model_routing.SESSION_KINDS): with its
        # billing it sets the prompt-cache TTL of each NEW native Claude session.
        # An artist's chat is interactive; a test harness may override the TTL itself.
        self.session_kind = "interactive"
        self.prompt_cache_ttl_override = None
        # Per route: (native ID, monotonic end) of its last model request, for
        # the cache-gap counts in receipts. In memory only.
        self._model_request_ends = {}
        # Auto routing (doc/angelo/model_routing.rst): this request's route when
        # Auto chose a cheaper measured model, its escalations so far, and
        # whether a live mutation may have happened (then nothing is re-run).
        self._turn_route, self._turn_escalations, self._turn_mutated = None, 0, False
        self._turn_observation = None
        # Whether each of the chat's recent Auto requests escalated (hysteresis).
        self._recent_escalations = []
        # The model that owns the current native context (per-model contexts).
        self._context_model = None
        # Standing consent for same-connection fast-tier consultations; the UI
        # sets it from the visible add-on preference before each request.
        self.helper_consent = False
        # Measurement runs only: Claude Code's refusal fallback off, so every
        # turn stays on the requested model (runtime_environment.session_environment).
        self.single_model_runs = False
        # Diagnostic runs only: Claude's thinking summaries in this chat (debug_thinking.py). Never saved.
        self.debug_thinking = False
        self.turn_started = None  # (request generation, time.monotonic()) of the latest provider attempt (live_progress).
        self.cancelled = False
        self.stops = 0   # Stops so far: a delivery prepared on a worker chat's lane checks it (worker_routing).
        self.timings = {}
        self._pump_started = None  # When the running pump_events section began.
        self.telemetry = TelemetryStore.shared(directory)
        self._request_metrics = None
        self._request_message_index = None
        self._request_text = ""   # The current request's own words (``_start_turn``).
        self.setup_required = False
        self.connection_error = False
        self.models = []
        self.models_loading = False
        self.models_error = ""
        self.references = ReferenceStore(directory, self.state["id"])
        self.attachments = []
        self.turn_attachments = []
        self.unsent_draft = None  # A message that never reached the agent, for the UI to put back (drafts.py).
        self.inbox = steering.Inbox()   # Messages sent while a turn runs: steered into it or queued (steering).
        self._turn_pending = []   # The pending messages the current request carries (chat_pending.dispatch_due).
        chat_pending.load(self)   # Its pending messages from before a relaunch, back paused.
        self.turn_outcome = None  # (status, stopped, not sent, rows) as the last turn ended (session_rail.turn_end).
        self.turn_options = None
        self.checkpoints = CheckpointStore(directory, self.state["id"])
        self.checkpoint_factory = None
        self.request_checkpoint = None
        self._turn_checkpoint_policy = dict(DEFAULT_POLICY)
        self.files = FileWorkspace(self.workspace, own=self.workspace)   # The chat's own folder.
        self.voice = None
        self.voice_status = ""
        self.thinking = {}
        self._thinking_message = None
        self._thinking_messages = {}
        self._thinking_times = {}
        # Runtime marker for an `External: <label>` CLI conversation (never
        # persisted; the label mapping lives in <state>/cli/clients.json).
        self.external_client = ""

    def emit(self, kind, data=None):
        metrics = self._request_metrics
        if not self._closing:
            if (kind in {"delta", "message_complete"} and (data or {}).get("text")
                    and (data or {}).get("_epoch", self._epoch) == self._epoch
                    and (data or {}).get("_generation", self._request_generation) == self._request_generation
                    and metrics):
                metrics.mark("first_text_ms")
            if kind in {"delta", "thinking"} and metrics and metrics.runtime == "codex":  # Claude counts its stream.
                usage_meter.streamed(metrics, len(str((data or {}).get("text") or "")))
            event_queue.put(self, kind, message_time.stamp_event(kind, data or {}))   # In order, never blocking or dropped (break-it 19C M-3).

    @property
    def api_key(self):
        return self._api_key

    @api_key.setter
    def api_key(self, value):  # Wherever a key is bound, the transcript's rows stop holding it (activity_rows).
        activity_rows.bind_key(self, value)

    def metrics_report(self, scope="SESSION", limit=20):
        if scope not in {"SESSION", "ALL"}:
            raise ValueError("Performance report scope must be SESSION or ALL")
        result = self.telemetry.report(self.state["id"] if scope == "SESSION" else None, limit)
        result["scope"] = scope
        return result

    def task_memory_context(self):
        return task_memory.render_context(self.state, self.document)

    def bind_project(self, receipt):
        """Host receipt only: restore a brief's saved-project scope, never authority."""
        with self.lock:
            self.state, rebound = bind_saved_memory(self.state, self.document,
                str(self.store.directory.resolve()), receipt)
        if rebound:
            self.version += 1
        return rebound

    def project_scope_for_restore(self, checkpoint_id, *, source_controller=None):
        return admit_restore_scope(self, checkpoint_id, source_controller=source_controller)

    def project_rebind_review(self):
        return rebind_review(self)

    def confirm_project_rebind(self, loaded_project, expected_revision):
        """UI-only explicit same-project notes transfer; no execution authority."""
        with self.lock:
            self.state = confirm_rebind_memory(self, loaded_project, expected_revision)
        self.version += 1
        return True

    def rebind_after_restore(self, document, checkpoint_id, *, project_scope=None):
        from .controller_recovery import rebind_after_restore
        return rebind_after_restore(self, document, checkpoint_id, project_scope=project_scope)

    def mark_memory_stale(self, reason="external_edit", evidence_id="", *, rescope=True):
        """Host lifecycle hook. It revokes scene evidence, never user goals (``rescope``: ``stale_memory``)."""
        with self.lock:
            self.state = task_memory.on_restore(self.state, self.document if rescope else None, reason=reason,
                profile_id=str(self.store.directory.resolve()), evidence_id=evidence_id)
            self.save()
        self.version += 1

    def _record_memory_result(self, call, result):
        try:
            self.state = task_memory.on_verified_result(self.state, call.document, call_id=call.id,
                tool=call.name, result=result, profile_id=str(self.store.directory.resolve()))
        except (TypeError, ValueError, OverflowError):
            # Oversized/non-public IDs or an isolated old document cannot
            # overwrite the memory scope. The result journal remains truthful.
            pass

    def _begin_metrics(self, *, new_request=True):
        """Begin a provider attempt; only a new human request renews recovery authority."""
        self._request_generation += 1
        self.turn_started = (self._request_generation, time.monotonic())  # The live row's clock (live_progress).
        if new_request:
            from . import session_inherit; session_inherit.ensure_barrier(self)
            self.recovery_barrier.clear(); self.recovery_barrier.observe(self._initial_recovery_evidence); self._initial_recovery_evidence = {}
        self._request_message_index = None
        self._request_text = ""   # The current request's own words (``_start_turn``).
        warm_probe = getattr(self.provider, "has_warm_runtime", None)
        warm = warm_probe() is True if callable(warm_probe) else self.provider is not None
        self._request_metrics = self.telemetry.begin(RequestMetrics(runtime_kind(self.state["provider"]), warm,
                                                                    session_id=self.state["id"]))
        self.timings = {"started": self._request_metrics.started}

    def _finish_metrics(self, status):
        if not self._request_metrics:
            return
        receipt = self._request_metrics.finish(status)
        if receipt:
            self.timings.update(receipt["phases"])
            self.telemetry.record(receipt)
            team_usage_reports.count_task(receipt)  # A completed team task, for the console's usage (no I/O).
            usage_meter.record(self.telemetry.directory, self.state["id"], receipt, self.state["provider"])  # No I/O here.

    def _measure(self, metrics, phase, callback):
        started = time.monotonic()
        try:
            return callback()
        finally:
            if metrics:
                metrics.add(phase, max(0, time.monotonic() - started) * 1000)

    def _precondition(self, call, executor):
        if call.metrics:
            call.metrics.count("precondition_checks")
        if call.name == "angelo_apply_recipe":
            return self._measure(call.metrics, "precondition_ms", lambda: self._recipe_precondition(call, executor))
        def bind():  # A rebound or camera-fixed program (program_camera): its camera read counts toward precondition_ms.
            arguments = program_camera.staged_program(call, executor, self.emit)
            return (self.files.precondition(call.name, arguments) if call.name in FILE_TOOLS
                    else context_folder_write.precondition(self, call) if call.name == context_folder_write.TOOL
                    else executor.precondition(call.name, arguments))
        return self._measure(call.metrics, "precondition_ms", bind)

    def _recipe_precondition(self, call, executor):
        """Expand a recipe once, on the main thread, then bind that exact program.

        Its exact revision and fingerprint bind both approval and later staging
        and commit. Nothing is re-expanded inside the commit's Undo operator.
        """
        if call.program_arguments is None:
            call.program_arguments = executor.recipe_program(call.arguments)
            # The transcript records the exact program the approval shows.
            self.emit("activity", {"id": call.id, "arguments": dict(call.arguments, program=call.program_arguments)})
        return executor.precondition("angelo_scene_program", call.program_arguments)

    def _binding_change(self, call, executor, current):
        """How the approved binding changed (program_context), or None for other tools."""
        describe = getattr(executor, "precondition_change", None)
        if not callable(describe):
            return None
        try:
            return describe(call.name, call.precondition, current)
        except Exception:
            return None

    def _fresh_precondition(self, call, executor):
        """``(precondition, None)`` or ``(None, error)``; a moved frame can fail a revision."""
        try:
            return self._precondition(call, executor), None
        except Exception as error:
            return None, error

    def _frame_rebind(self, call, executor):
        """The executor's frame-only rebind of this approved program (program_context), or None."""
        rebind = getattr(executor, "rebind_program", None)
        if call.name not in CONTEXT_BOUND_PROGRAMS or call.precondition is None or not callable(rebind):
            return None
        program = call.program_arguments if call.program_arguments is not None else call.arguments
        if getattr(call, "orbit_moves_with_time", False):  # program_camera: placed around a camera at that frame.
            return {"refused": "The current frame changed, and an orbit was measured from a camera that moves with time",
                    "error_code": "FRAME_CHANGED"}
        try:
            return rebind("angelo_scene_program", program, call.precondition)
        except Exception:
            return None

    def _rebind_once(self, call, executor, current, failure):
        """The precondition after a frame-only move, rebound once; otherwise raise the actual reason.

        The rebound program differs from the approved one only in the current
        revisions of inputs proven unchanged at the approved frame; it is
        recorded as the call's staged program (``program_arguments``).
        """
        moment = "after approval; nothing was staged or changed"
        outcome = self._frame_rebind(call, executor)
        if isinstance(outcome, dict) and "arguments" in outcome:
            if call.context_rebinds >= MAX_CONTEXT_REBINDS:
                raise RefusalError(refusal_message(outcome["reason"] + " again", moment), code="FRAME_CHANGED")
            call.context_rebinds += 1
            call.program_arguments = outcome["arguments"]
            if call.metrics:
                call.metrics.count("frame_rebinds")
            self.emit("activity", {"id": call.id, "status": "running",
                "arguments": dict(call.arguments, program=call.program_arguments), "result": {
                "status": "staging", "final": False, "scene_changed": False,
                "note": outcome["reason"] + " before staging. Its objects are unchanged, so the approved program "
                        "stages at the current frame; nothing had been staged or changed."}})
            return outcome["precondition"] if call.automatic else prepare_review(call, outcome["precondition"])
        if isinstance(outcome, dict) and outcome.get("refused"):
            raise RefusalError(refusal_message(outcome["refused"], moment), code=outcome.get("error_code", "FRAME_CHANGED"),
                               details=outcome.get("refusal_details"))
        if failure is not None:
            raise failure
        change = self._binding_change(call, executor, current)
        from .program_context import change_code
        raise RefusalError(changed_message(change, moment)
                           or "The target changed after approval; staged work was not started", code=change_code(change))

    def _waiting_for_playback(self, call, executor):
        """Hold a program's staging while animation playback moves its bound frame.

        The call's normal expiry bounds the wait. Nothing is staged meanwhile.
        """
        if call.name not in CONTEXT_BOUND_PROGRAMS:
            return False
        probe = getattr(executor, "playback_running", None)
        try:
            playing = bool(probe()) if callable(probe) else False
        except Exception:
            playing = False
        if not playing:
            if call.waiting_for_playback:
                call.waiting_for_playback = False
                call.shown_status = self.status = "Staging native program"
            return False
        if not call.waiting_for_playback:
            call.waiting_for_playback = True
            call.shown_status = self.status = "Waiting for animation playback to stop"
            if call.metrics:
                call.metrics.count("playback_waits")
            self.emit("activity", {"id": call.id, "status": "running", "result": {
                "status": "waiting", "final": False, "scene_changed": False, "note": PLAYBACK_WAIT_NOTE}})
        return True

    def _restart_staging(self, call, result):
        """Stage the same approved program again after its frame moved, if nothing was written.

        Only a frame change qualifies (``context_changed == "frame"``), never for
        a consumed preview, never after a live mutation started or with pending
        cleanup, and only while a rebind remains: the restarted staging must
        still find every declared input unchanged before it rebinds.
        """
        if (not isinstance(result, dict) or result.get("context_changed") != "frame"
                or call.name not in CONTEXT_BOUND_PROGRAMS or call.mutation_started or call.committing
                or result.get("scene_changed") is not False or result.get("partial_changes_possible")
                or result.get("cleanup_pending") or result.get("cleanup_error")
                or call.staging_restarts >= MAX_STAGING_RESTARTS or call.context_rebinds >= MAX_CONTEXT_REBINDS):
            return False
        if self._discard_native_job(call):
            return False
        call.executing = call.commit_requested = False
        call.staging_restarts += 1
        if call.metrics:
            call.metrics.count("staging_restarts")
        self.emit("activity", {"id": call.id, "status": "running", "result": {
            "status": "staging", "final": False, "scene_changed": False,
            "note": "The current frame changed while the program was staged; the stage was discarded and the "
                    "same approved program stages again. Nothing was changed."}})
        return True

    def _connect_runtime(self, context, voice=False):
        def connect():
            if voice:
                # Realtime notifications identify a thread, not a client request.
                # A fresh voice thread fences delayed prior activation events.
                context.state["native_id"] = None
            if self.provider is None:
                provider_class = provider_type(context.state["provider"], CodexProvider, ClaudeProvider)
                self.provider = getattr(self, "provider_factory", provider_class)(context, context.settings)  # A worker's: worker_chat_hosted.
                starter = getattr(self.provider, "start_voice_thread", None) if voice else None
                return (starter or self.provider.connect)()
            # The connection/billing scope survives, but its request context
            # must be fresh. Retained old contexts can never acquire this turn.
            binder = getattr(self.provider, "bind_request", None)
            if callable(binder):
                binder(context)
            else:
                self.provider.controller = context
            if voice:
                starter = getattr(self.provider, "start_voice_thread", None)
                return starter() if callable(starter) else self.provider.connect()
            # A Codex provider whose app-server a prewarm started, or whose verified tier limits changed, reconnects.
            unconnected = getattr(self.provider, "needs_connect", False) is True or (callable(r := getattr(self.provider, "refresh_limits", None)) and r())
            return self.provider.connect() if not context.state["native_id"] or unconnected else context.state["native_id"]
        return self._measure(self._request_metrics, "runtime_start_ms", connect)

    def session_cache_ttl(self):
        """The prompt-cache TTL of this chat's current native Claude session, or None.

        A session keeps one TTL for its whole life (switching partly misses the
        cached prefix): the recorded one, even where today's policy would choose
        another, or for a session recorded before Angelo chose TTLs, what Claude
        Code chose then. A new session follows ``model_routing.cache_ttl`` for
        this chat's ``session_kind`` and billing route (1h for an interactive
        chat on a subscription, an API key or a team's gateway key).
        """
        mode = self.state["provider"]
        try:
            if runtime_kind(mode) != "claude":
                return None
        except ValueError:
            return None
        billing = billing_kind(mode)  # API_KEY for a personal key and a team's gateway key alike.
        native_id = self.state.get("native_id")
        if native_id:
            entry = self.state["runtime_sessions"].get(self.context_key(), {})
            if entry.get("native_id") == native_id and entry.get("cache_ttl") in PROMPT_CACHE_TTLS:
                return entry["cache_ttl"]
            return "1h" if billing == "SUBSCRIPTION" else "5m"
        if self.prompt_cache_ttl_override in PROMPT_CACHE_TTLS:
            return self.prompt_cache_ttl_override
        return model_routing.cache_ttl("claude", self.session_kind, billing)

    def context_key(self):
        """``runtime_sessions`` key of the chat's current native context."""
        return context_key(self.state.get("connection_id"), self.state["provider"], self.state.get("context_slot"))

    def _drop_contexts(self, base_key):
        """Forget every native context of one connection (or legacy mode key)."""
        for key in [key for key in self.state["runtime_sessions"] if key.split("#", 1)[0] == base_key]:
            del self.state["runtime_sessions"][key]

    def _select_model_context(self, model):
        """Claude & Codex: switch to the native context of ``model`` on this connection, between turns."""
        try:
            if runtime_kind(self.state["provider"]) not in ("claude", "codex"):
                return
        except ValueError:
            return
        owner, slot = context_rebase.resolved_model(self, model) or "default", self._model_context_slot(model)
        if slot == self.state.get("context_slot"):
            self._context_model = owner
            return
        self.remember_runtime()
        if self.provider:
            threading.Thread(target=self.provider.close, daemon=True).start()
        self.provider, self._runtime_context = None, None
        self._epoch += 1
        self.state["context_slot"] = slot
        target = self.state["runtime_sessions"].get(context_key(self.state.get("connection_id"),
                                                                self.state["provider"], slot), {})
        self.state["native_id"] = target.get("native_id")
        self.state["toolset_version"] = target.get("toolset_version", TOOLSET_VERSION)
        self._context_model = owner

    def _model_context_slot(self, model):
        """The context slot ``model`` uses on this connection (``_select_model_context``): None is the base."""
        resolved = context_rebase.resolved_model(self, model)
        owner = resolved or "default"
        entry = self.state["runtime_sessions"].get(route_key(self.state.get("connection_id"), self.state["provider"]), {})
        stored = model_profiles.migrate_model(entry.get("model"), self.state["provider"])
        if not entry.get("native_id") or stored in (None, owner) or (stored == "default" and resolved and resolved == context_rebase.resolved_model(self, "")):
            return None
        return owner

    def capability_profile(self, options=None, *, complexity=None):
        """This connection's ``model_routing`` profile from its own catalog, or None."""
        from . import chat_settings
        options = clean_options(self.state.get("options") if options is None else options)
        try:
            runtime = runtime_kind(self.state["provider"])
        except ValueError:
            return None
        if not self.state.get("connection_id"):
            return None
        billing = billing_kind(self.state["provider"])  # A team connection pays per token with the org's keys.

        def effort(identity):   # What this chat's request would run that model at: adaptive, pinned or default.
            return chat_settings.resolved_turn_effort(self, dict(options, model=identity), runtime, complexity=complexity)
        return model_profiles.capability_profile(self.state["connection_id"], runtime, billing, self.models,
                                                 effort=effort, cache_ttl=self.session_cache_ttl() or "5m")

    def _auto_route(self, options, *, complexity=None, images=0):
        """Auto for the Default row, behind the measured-capability gate (Claude and Codex)."""
        if options["model"] or self.settings.get("model") or options["fast"]:
            return None
        profile = self.capability_profile(options, complexity=complexity)
        if profile is None or profile["runtime"] not in ("claude", "codex"):
            return None
        recent = sum(1 for escalated in self._recent_escalations[-model_routing.STICKY_WINDOW:] if escalated)
        try:
            return model_routing.auto_route(profile, task={"images": images},
                                            session_kind=self.session_kind, recent_escalations=recent)
        except ValueError:
            return None  # An unusable profile never blocks a request; Default runs.

    def _after_turn(self, data):
        """Main thread, after a request finished: escalate once, or suggest a stronger model."""
        route, trigger = self._turn_route, data.get("trigger")
        step = None
        if route is not None and trigger is not None and not self.cancelled and data.get("status") != "interrupted":
            step = model_routing.next_step(route, trigger, committed=self._turn_mutated,
                                           escalations=self._turn_escalations, rejections=CLAUDE_PLAN_REJECTIONS)
        if route is not None and self._turn_escalations == 0:
            escalating = step is not None and step.action == "escalate"
            self._recent_escalations = (self._recent_escalations + [escalating])[-model_routing.STICKY_WINDOW:]
        if step is None or step.action == "suggest":   # The message ended: Auto continues nothing (message_end).
            if step is not None:
                self._append_row({"role": "system", **ui_text.notice(
                    "A stronger model on this connection, {model}, may handle this request better ({reason}). Choose it in "
                    "the model picker to retry; nothing is retried automatically.", model=step.rung.model, reason=step.reason)})
                self.version += 1
            return message_end.ended(self, data)
        self._append_row({"role": "system", **ui_text.notice(
            "Auto asked {model} instead ({reason}); nothing had been applied to the scene.", model=step.rung.model, reason=step.reason)})
        self._turn_route = dataclasses.replace(route, model=step.rung.model, tier=step.rung.tier,
                                               effort=step.rung.effort, ladder=route.ladder[1:])
        self._turn_escalations += 1
        try:   # The request again, with the steers its first try read, in order (steering_delivery).
            self._start_turn(steering_delivery.with_steers(self._request_text, self._request_steers()),
                             self._turn_observation, user_row=False)
        except Exception as error:
            self._append_row({"role": "error", "text": self.redact(error), "i18n": getattr(error, "i18n", None)})
            self.version, data["status"] = self.version + 1, "failed"   # Not a normal end (chat_pending.turn_ended).
            message_end.ended(self, data)   # Final failure, including pending-message status and goal accounting.

    def _request_steers(self):
        """The texts of the steers the current request read, oldest first (never one withdrawn unread)."""
        index, rows = self._request_message_index, self.state["messages"]
        start = index + 1 if type(index) is int else len(rows)
        return [row["text"] for row in rows[start:] if row.get("steer") is True and row.get("withdrawn") is not True]

    def standing_consent(self, call, binding):
        """Whether a consultation may run without its approval click.

        Only with the person's setting on (``helper_consent``), on THIS chat's
        own connection and billing mode, for a model the published profiles
        list as a fast tier. Any other account, provider or model keeps the
        per-consultation approval.
        """
        model = model_profiles.resolve(call.arguments.get("model", ""))
        return bool(self.helper_consent and call.arguments.get("connection_id") == self.state.get("connection_id")
                    and binding.get("provider") == self.state["provider"]
                    and model is not None and model_profiles.MODELS[model]["tier"] == "fast")

    def _record_route(self):
        """The receipt's route: mode, requested model, effort sent, Fast, cache TTL and gap."""
        metrics, options = self._request_metrics, self.turn_options or clean_options(self.state.get("options"))
        mode = self.state["provider"]
        try:
            runtime = runtime_kind(mode)
        except ValueError:
            return
        if metrics is None:
            return
        metrics.set_route(mode=mode, requested_model=options["model"] or self.settings.get("model") or "",
                          effort=request_effort(self, options, runtime), fast=options["fast"],
                          cache_ttl=self.session_cache_ttl(),
                          cache_gap=cache_gap(self._model_request_ends.get(self.context_key()),
                                              self.state.get("native_id"), time.monotonic()),
                          auto=self._turn_route is not None, escalation=self._turn_escalations,
                          single_model=self.single_model_runs)

    def record_model_round(self, *, request_fence=None):
        """Claude's host-visible typed-plan round, not Codex internal calls."""
        metrics = self._request_metrics
        if request_fence is not None and (not request_fence.matches(self) or self.cancelled):
            return
        self.recovery_barrier.step()  # The previous round's plan ran; this round's has not (request_recovery).
        if metrics and metrics.runtime == "claude":
            metrics.count("model_rounds")

    def record_provider_turn(self, *, request_fence=None):
        """Host-visible provider request, never an estimate of internal calls."""
        metrics = self._request_metrics
        if request_fence is not None and (not request_fence.matches(self) or self.cancelled):
            return
        if metrics:
            metrics.count("provider_turn_requests")

    def record_provider_accepted(self, *, request_fence=None):
        """Keep the acknowledged input's context snapshot (ledger_events)."""
        ledger_events.record_accepted(self, request_fence=request_fence)
        if not self.cancelled and (request_fence is None or request_fence.matches(self)):
            request_submissions.delivered(self)

    def record_runtime_start(self, milliseconds, *, cold=True, request_fence=None):
        """Deferred native launch time, never inference or fabricated warmth.

        Providers report measured launch/initialize work that did not happen
        inside connect(). Stale callbacks cannot modify the next receipt.
        """
        metrics = self._request_metrics
        if (request_fence is not None and (not isinstance(request_fence, RequestFence) or not request_fence.matches(self))
                or self.cancelled or metrics is None
                or type(milliseconds) not in {int, float} or not math.isfinite(milliseconds) or milliseconds < 0):
            return
        with metrics.lock:
            if not metrics.finished:
                metrics.add("runtime_start_ms", milliseconds)
                if cold is True:
                    metrics.warm = False

    def record_provider_usage(self, usage, *, request_fence=None):
        """One completed provider turn's runtime-reported usage; None is unmeasured.

        Like the other provider callbacks, a stale or cancelled request cannot
        add a turn to the next request's receipt.
        """
        metrics = self._request_metrics
        if (request_fence is not None and (not isinstance(request_fence, RequestFence) or not request_fence.matches(self))
                or self.cancelled or metrics is None):
            return
        metrics.provider_usage(usage)
        # A Claude typed-plan round is one model call: its prompt size is the
        # native context's size (context_ledger compaction, context rebase).
        if metrics.runtime == "claude" and isinstance(usage, dict) and type(usage.get("input_tokens")) is int:
            ledger_events.record_round(self, usage["input_tokens"])

    def record_context_tokens(self, tokens, *, request_fence=None):
        """Record the current Codex prompt size (ledger_events)."""
        ledger_events.record_tokens(self, tokens, request_fence=request_fence)

    def record_context_fact(self, name, value, *, request_fence=None):
        ledger_events.record_fact(self, name, value, request_fence=request_fence)

    def record_context_compaction(self, *, request_fence=None):
        """Record compaction of this request's native context (ledger_events)."""
        ledger_events.record_compaction(self, request_fence=request_fence)

    def _main_thread_block(self, metrics, started):
        """Record one contiguous main-thread section as this request's peak."""
        if metrics:
            metrics.peak("main_thread_block_ms", max(0, time.monotonic() - started) * 1000)

    def _approval_wait(self, call):
        if call.approval_started is not None and call.metrics:
            call.metrics.add("approval_wait_ms", 0 if call.automatic else max(0, time.monotonic() - call.approval_started) * 1000)
        call.approval_started = None

    def ensure_request_checkpoint(self, staging=False):
        """Main-thread first-approved-edit hook; never save a stage as baseline.

        EVERY_REQUEST has already populated request_checkpoint. An explicitly
        deferred policy can use this same factory before files/native staging.
        """
        if self.request_checkpoint or not self.checkpoint_factory:
            return self.request_checkpoint
        checkpoint = self._measure(self._request_metrics, "checkpoint_ms", self.checkpoint_factory)
        if checkpoint:
            self.request_checkpoint = checkpoint["id"]
            self.emit("request_checkpoint", {"id": self.request_checkpoint,
                "scope": "before_native_staging" if staging else "before_first_approved_edit",
                "generation": self._request_generation, "message_index": self._request_message_index})
        return self.request_checkpoint

    def _initial_request_checkpoint(self):
        self._turn_checkpoint_policy = CheckpointPolicyStore(self.store.directory).load()
        self.request_checkpoint = None
        if self.checkpoint_factory and requires_capture(self._turn_checkpoint_policy):
            checkpoint = self._measure(self._request_metrics, "checkpoint_ms", self.checkpoint_factory)
            self.request_checkpoint = checkpoint["id"] if checkpoint else None
        return self.request_checkpoint

    def requires_mutation_checkpoint(self, name):
        """Scene/file edits only; private notes, UI and paid monitoring are not edits (mutation_checkpoints)."""
        from .mutation_checkpoints import takes_checkpoint
        return takes_checkpoint(name)

    def is_native_action(self, name):
        if name in FILE_TOOLS or name in {"angelo_memory_read", "angelo_memory_update", "angelo_read_reference",
                                         "angelo_agent_metrics", "angelo_agent_capabilities", "angelo_blender_api", "angelo_script",
                                         "angelo_expand_recipe", "angelo_discard_preview", "angelo_set_workspace_mode",
                                         "angelo_app_feature", "angelo_engine_link_status", "angelo_engine_link", "angelo_download", context_folder_write.TOOL,
                                         attachment_file.TOOL} | FLOW_NAMES:
            return False
        return (name not in STUDIO_NAMES and not name.startswith(("angelo_team_", "angelo_library_"))) or name in {"angelo_studio_import_3d", "angelo_team_library_import", "angelo_library_import"}

    def _discard_native_job(self, call):
        preparation = call.native_preparation or call.finished_preparation
        if call.native_preparation is not None and not preparation.leaving:
            return {"staging_cleanup_pending": True}
        job = preparation.job if preparation is not None else self.native_jobs.get(call.id)
        if self.native_jobs.get(call.id) is job:
            self.native_jobs.pop(call.id, None)
        if preparation is not None:
            if preparation.cleanup_started:
                return {}
            preparation.cleanup_started = True
        if job is None:
            return {}
        # Program cleanup owns Blender Main IDs: never call it on a provider worker.
        if threading.current_thread() is not threading.main_thread():
            cleanup = deferred_stage_cleanup.defer_discard(self, job)
        else:
            try:
                cleanup = stage_recheck.cleanup_facts(job.cancel())
            except Exception as error:
                retry_error = (_preparation_error_result(error)["error"] if preparation is not None else str(error))[:1000]
                cleanup = deferred_stage_cleanup.defer_retry_discard(self, call, job, retry_error)
        if cleanup:
            call.staging_cleanup = stage_recheck.merge_cleanup(getattr(call, "staging_cleanup", None), cleanup)
        return cleanup

    def supports_native_job(self, call, executor=None):
        if call.name == "angelo_scene_program" and agent_catalog_ux.is_read_only_program(call.arguments): return False
        supports = getattr(executor, "supports_native_job", None)
        if callable(supports):
            return supports(call.name) is True
        names = getattr(executor, "native_job_tools", ())
        names = names if isinstance(names, (tuple, list, set, frozenset)) else ()
        return call.name in names or call.name in {"angelo_scene_program", "angelo_accept_preview", "angelo_apply_recipe"}

    def _start_native_job(self, call, executor):
        return program_completion.start_native_job(call, executor)

    def approve_tool(self, call, executor, document):
        """Authorize staging, not a live edit. Return False for the legacy path.

        UI calls this *outside* its Undo operator. A timer later starts/polls
        staging; the only real edit is commit_native_job in a separate operator.
        """
        executor, document = bound_target(self, executor, document)  # A worker Blender's chat: its own (worker_routing).
        if not self.supports_native_job(call, executor):
            return False
        if not self._tool_available(call, document):
            return True
        if coach_controls.is_read_only(self):
            self.finish_tool(call, {"error_code": 'READ_ONLY', "error": coach_controls.read_only_error(self, "This chat is read-only; no staged change was applied")})
            return True
        if call.authorized or call.executing:
            return True
        if not call.approval:
            self.finish_tool(call, {"error_code": 'OWNERSHIP', "error": "A native program requires an explicit or configured bounded approval"})
            return True
        self._approval_wait(call)
        call.approved = True
        call.authorized, call.staging, call.approval = True, True, False
        call.shown_status = self.status = "Staging native program"
        self.emit("activity", {"id": call.id, "status": "running", "result": {
            "status": "staging", "final": False, "scene_changed": False,
            "note": "Approved staged work; the live document has not been changed."}})
        return True

    native_job_status = pending_delivery.native_job_status

    def _preview_token(self, card, record):
        value = {"preview_id": card["preview_id"], "stage_id": card["stage_id"],
                 "program": record["program"], "delta": record["delta"], "checks": card["checks"],
                 "document": _recovery_value(card["document"])}
        return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                         separators=(",", ":")).encode("utf-8")).hexdigest()

    def _retain_preview_card(self, call, job, result):
        identity = result["preview_id"]
        record = job.previews.get(identity, job.owner)
        card = {"preview_id": identity, "call_id": call.id, "stage_id": job.id, "state": "PREVIEW",
                "document": call.document, "owner": job.owner, "store": job.previews,
                "arguments": record["program"], "changes": record["delta"],
                "checks": result.get("checks", []), "summary": result.get("readable_summary", "Isolated staged preview; no live changes"),
                "result": result, "created": time.monotonic()}
        card["preview_token"] = self._preview_token(card, record)
        for expired in list(self._native_preview_cards):
            if expired not in job.previews.records:
                self._native_preview_cards.pop(expired, None)
        self._native_preview_cards[identity] = card

    def inspect_native_preview(self, preview_id):
        """Inspect this chat's exact retained result even after inference ended."""
        card = self._native_preview_cards.get(preview_id)
        if card is None or card["document"] != self.document or self.document_invalid:
            raise ValueError(ui_text.rpt_("This preview is unavailable or belongs to a different document"))
        try:
            record = card["store"].get(preview_id, card["owner"])
        except Exception as error:
            self._native_preview_cards.pop(preview_id, None)
            raise ValueError("This preview expired, was discarded, or was invalidated") from error
        descriptor = {key: card[key] for key in ("preview_id", "call_id", "stage_id", "state", "checks", "summary", "result")}
        descriptor.update(arguments=record["program"], changes=record["delta"],
                          preview_token=self._preview_token(card, record), scene_changed=False)
        stage_recheck.report_kept(descriptor, record["stage"])
        return json.loads(json.dumps(descriptor, ensure_ascii=False, allow_nan=False))

    def native_previews(self):
        output = []
        for identity in list(self._native_preview_cards):
            try:
                output.append(self.inspect_native_preview(identity))
            except (ValueError, TypeError):
                pass
        return output

    def accept_native_preview(self, preview_id, executor, document, preview_token):
        """Human UI continuation: authorize this exact stage, never commit here."""
        if self.busy or (self._worker and self._worker.is_alive()) or self._closing or document != self.document or self.document_invalid:
            raise ValueError("Finish or Stop the current request before accepting a retained preview")
        if edit_tool_hold.running():   # Its snapshot saves the whole document: never under the person's tool.
            raise ValueError(display_text.Text(ui_text.n_("Finish the tool you are using, then accept the preview")))
        descriptor = self.inspect_native_preview(preview_id)
        if not isinstance(preview_token, str) or preview_token != descriptor["preview_token"]:
            raise ValueError("The exact preview changed; reopen the review before accepting")
        if coach_controls.is_read_only(self):
            raise ValueError(coach_controls.read_only_error(self, "This chat is read-only; a retained preview cannot be accepted"))
        self._begin_metrics()
        try:
            self._initial_request_checkpoint()
        except Exception as error:
            self._finish_metrics("failed")
            raise ValueError("The preview acceptance snapshot could not be captured; the preview was not consumed") from error
        self.cancelled, self.busy = False, True
        self.store.seal(len(self.state["messages"]))  # The journal encodes this request's rows on each save.
        call_id = "ui-preview/" + str(uuid.uuid4())
        replies = []
        self.request_tool(call_id, "angelo_accept_preview", {"preview_id": preview_id}, replies.append, enqueue=False)
        call = self.pending.get(self.state["id"] + "/" + call_id)
        if call is None:
            self.busy = False
            self._finish_metrics("failed")
            raise ValueError(replies[0].get("error", "Preview acceptance was not admitted") if replies else "Preview acceptance was not admitted")
        call.local = True
        coach_controls.remember_preview(call, descriptor)
        try:
            call.precondition = self._precondition(call, executor)
            if not self._tool_available(call, document):
                return False
            self.ensure_request_checkpoint(staging=True)
            if not self._tool_available(call, document):
                return False
            call.approval = True
            self.approve_tool(call, executor, document)
        except Exception as error:
            self.finish_tool(call, {"error_code": refusal_code(error), "error": str(error), "scene_changed": False})
            return False
        accepted = self.pending.get(call.id) is call and call.authorized
        if accepted:
            # This is the human's local UI intent, not a new provider turn.
            # Emit only after fresh validation/authorization and actual capture;
            # the next UI pump records it before any native staging quantum.
            self.emit("message", {"role": "user", "text": "Accept this reviewed staged preview (human UI action; no model request).",
                "request_kind": "native_preview_accept", "preview_id": preview_id, "call_id": call.id,
                "checkpoint": self.request_checkpoint,
                "checkpoint_scope": "before_request" if requires_capture(self._turn_checkpoint_policy) else "before_native_staging"})
        return accepted

    def discard_native_preview(self, preview_id, executor=None, document=None):
        card = self._native_preview_cards.get(preview_id)
        if card is None or document is not None and document != self.document:
            return False
        result = card["store"].discard(preview_id, card["owner"])
        self._native_preview_cards.pop(preview_id, None)
        self.emit("activity", {"id": card["call_id"] + "/discard", "tool": "angelo_discard_preview",
            "arguments": {"preview_id": preview_id}, "status": "completed", "result": result})
        return True

    def invalidate_native_stages(self, reason="Native document state changed", *, persist=True):
        for call in list(self.pending.values()):
            if call.staging and not call.mutation_started and (not call.committing or call.native_preparation is not None):
                self.finish_tool(call, {"error_code": 'CANCELLED', "error": reason, "scene_changed": False, "partial_changes_possible": False}, persist=persist)
        for identity in list(self._native_preview_cards):
            try:
                self.discard_native_preview(identity)
            except Exception:
                self._native_preview_cards.pop(identity, None)

    def _pump_native_jobs(self, executor, document, budget, commit_mutation):
        if pending_delivery.retire_native_cleanup(self, budget):   # At most one cleanup/staging/commit quantum a tick.
            return
        for call in list(self.pending.values()):
            if budget.exhausted:
                return
            if not call.authorized or not call.staging:
                continue
            budget.admissions += 1
            if not self._tool_available(call, document):
                continue
            job = self.native_jobs.get(call.id)
            if job is None:
                try:
                    from .program_jobs import WRITER, WriterBusyError
                    if WRITER.owner is not None:
                        document_scene.wait_on_lease(call, WRITER.owner)   # A held chat's lease stops no clock.
                        continue
                except ImportError:
                    WriterBusyError = ()
                try:
                    if self._waiting_for_playback(call, executor):
                        continue
                    current, failure = self._fresh_precondition(call, executor)
                    if not self._tool_available(call, document):
                        continue
                    if failure is not None or (call.precondition is not None and not stale_binding.same(current, call.precondition)):
                        current = self._rebind_once(call, executor, current, failure)
                    call.precondition = current
                    self.ensure_request_checkpoint(staging=True)
                    status = deferred_stage_cleanup.start_native_job(
                        self, call, document, budget,
                        lambda: self._measure(call.metrics, "staging_ms", lambda: self._start_native_job(call, executor)))
                    if status == "continue":
                        continue
                    if status == "started" and call.metrics:
                        call.metrics.count("tool_executions")
                except WriterBusyError:
                    continue
                except Exception as error:
                    self.finish_tool(call, error_result(error, scene_changed=False, partial_changes_possible=False))
                return
            if getattr(job, "writer_suspended", False) and not document_scene.resume_writer(call, job):
                continue   # Its accepted stage, kept while its chat was held, waits for the lease (break-it R5-M-2).
            if call.commit_requested:
                continue
            if job.ready_to_commit:
                if commit_mutation:
                    budget.executions += 1
                    call.commit_requested = True
                    try:
                        commit_mutation(call)
                    except Exception as error:
                        self.finish_tool(call, error_result(error, scene_changed=False, partial_changes_possible=False))
                return
            budget.executions += 1
            try:
                # The job times its own checks and read-back, so a poll that
                # fuses phases still reports verification apart from staging.
                verified = getattr(job, "verification_ms", 0.)
                if call.metrics:
                    call.metrics.mark("first_native_action_ms")
                direct = [False, 0.]  # [committed, commit_elapsed_seconds]
                if (commit_mutation is not None and call.approved and getattr(job, "supports_direct_commit", False)
                        and getattr(job, "program", {}).get("mode") == "APPLY" and getattr(job.backend, "fuse_phases", False)):
                    def _direct_commit():
                        if self.pending.get(call.id) is not call or not self._tool_available(call, document):
                            return
                        call.commit_requested, direct[0], t0 = True, True, time.monotonic()
                        try:
                            commit_mutation(call)
                        except Exception as error:
                            self.finish_tool(call, error_result(error, scene_changed=False, partial_changes_possible=False))
                        finally:
                            direct[1] = max(0., time.monotonic() - t0)
                    t_poll = time.monotonic()
                    try:
                        result = job.poll(commit_if_ready=_direct_commit)
                    finally:
                        if call.metrics:
                            call.metrics.add("staging_ms", max(0., time.monotonic() - t_poll - direct[1]) * 1000)
                else:
                    result = self._measure(call.metrics, "staging_ms", job.poll)
                if call.metrics:
                    call.metrics.count("native_steps")
                    spent = getattr(job, "verification_ms", 0.) - verified
                    if spent > 0:
                        call.metrics.add("verification_ms", spent)
                        call.metrics.count("verification_samples")
                if direct[0]:
                    return
                if self.pending.get(call.id) is not call:
                    # Stop or document change during a bounded poll revoked it.
                    self._discard_native_job(call)
                    if isinstance(result, dict) and result.get("status") == "preview":
                        try:
                            job.previews.discard(result["preview_id"], job.owner)
                        except Exception:
                            pass
                    return
                if not self._tool_available(call, document):
                    return
                if isinstance(result, dict) and result.get("final"):
                    if self._restart_staging(call, result):
                        return
                    if result.get("status") == "preview":
                        self._retain_preview_card(call, job, result)
                    self.finish_tool(call, result)
                else:
                    self.emit("activity", {"id": call.id, "status": "running", "result": result})
            except Exception as error:
                self.finish_tool(call, error_result(error, scene_changed=False, partial_changes_possible=False))
            return


    def set_document(self, document):
        document = bound_target(self, None, document)[1]
        from .document_work import set_document   # Another file invalidates it; the same file reopened never does.
        set_document(self, document)

    def remember_runtime(self, synced_length=None):
        key = self.context_key()
        previous = self.state["runtime_sessions"].get(key, {})
        entry = {"native_id": self.state.get("native_id"), "toolset_version": self.state.get("toolset_version", 1),
                 "synced_length": previous.get("synced_length", 0) if synced_length is None else synced_length}
        # The ledger, measured size, identifier table, cache TTL and owning model describe one native context only.
        if previous.get("native_id") == entry["native_id"] and entry["native_id"]:
            for field in ledger_events.CONTEXT_FIELDS:
                if field in previous:
                    entry[field] = previous[field]
        if entry["native_id"] and "cache_ttl" not in entry:
            ttl = getattr(self._runtime_context, "prompt_cache_ttl", None)
            if ttl in PROMPT_CACHE_TTLS:
                entry["cache_ttl"] = ttl
        if entry["native_id"] and "model" not in entry and self._context_model:
            entry["model"] = self._context_model
        self.state["runtime_sessions"][key] = entry
        self._route_models[route_key(self.state.get("connection_id"), self.state["provider"])] = list(self.models)

    def invalidate_runtime(self, connection_id=None):
        """Never resume a context after reauthentication, removal or restore."""
        if connection_id is None:
            self.state["runtime_sessions"].clear()
        else:
            self._drop_contexts(connection_id)
            retire_codex_runtimes(connection_id)  # Its shared app-server closes once its chats' providers close.
        if connection_id is None or self.state.get("connection_id") == connection_id:
            if self.busy:
                self.stop()
            else:
                self.cancel_tools("The native runtime was invalidated; staged edits were discarded")
            self._epoch += 1
            if self.provider:
                threading.Thread(target=self.provider.close, daemon=True).start()
            self.provider, self._runtime_context = None, None
            self.state["native_id"] = None
            self.busy = False
        if connection_id and self.selection_connection_id == connection_id:
            self._next_binding = None
            self.state["next_route"] = None
        for key, job in list(self.delegate_jobs.items()):
            if connection_id is None or job.connection_id == connection_id:
                job.cancel()
                if key in self.pending:
                    self.finish_tool(self.pending[key], {"error_code": 'OWNERSHIP', "error": "The delegated connection was invalidated"})
        save_or_owe_if_leased(self)

    def runtime_context(self):
        if (self._runtime_context is None
                or not self._runtime_context.request_fence.matches(self)):
            self._runtime_context = RuntimeContext(self, self.state["provider"], self.settings, self.api_key,
                                                   self.state.get("connection_id"), self._epoch)
        self._runtime_context.begin(self.turn_options, self.turn_attachments, self.state["messages"])
        self._bind_session(self._runtime_context)
        self._runtime_context.escalate_on_low_confidence = bool(
            self._turn_route is not None and self._turn_route.ladder
            and self._turn_escalations < model_routing.AUTOMATIC_ESCALATIONS)
        if self._turn_history is not None:
            self._runtime_context.state["messages"] = list(self._turn_history)
        return self._runtime_context

    def _bind_session(self, context):
        """What a request's native session is launched with besides its options: cache TTL, context, model policy and
        a diagnostic run's thinking display (debug_thinking; a prewarmed launch carries it too, runtime_prewarm)."""
        context.prompt_cache_ttl = self.session_cache_ttl()
        context.context_key = self.context_key()
        context.single_model, context.debug_thinking = self.single_model_runs, self.debug_thinking is True
        context.claude_direct_tools = claude_direct.requested()   # Opt-in (ANGELO_CLAUDE_DIRECT_TOOLS=1): claude_direct.py.

    def new_chat(self, document):
        if self.busy:
            raise RuntimeError("Stop the current turn before starting a new chat")
        if self.provider:
            threading.Thread(target=self.provider.close, daemon=True).start()
        self.cancel_tools("The chat changed; staged edits were discarded")
        self.invalidate_native_stages("The chat changed; retained previews were discarded")
        if deferred_stage_cleanup.settle_on_close(self):
            save_observed_state(self)
        self._epoch += 1
        self._request_generation += 1
        self._runtime_context = None
        self.provider = None
        self._script_consent = None
        chat_pending.save(self, final=True)   # The old chat keeps its pending messages; the new one starts with none.
        self.inbox, self._pending_saved, self._pending_refused_at = steering.Inbox(), None, None
        self.state = self.store.new(self.state["provider"])
        self.store.seal(0)
        self.files = FileWorkspace(chat_workspace.ensure(self.store.directory, self.state["id"]), own=self.workspace)
        self._project_owner = object()
        self.document = document
        self.document_invalid, self.awaited_file = False, None
        self._items.clear()
        self._activities.clear()
        self.thinking.clear()
        self._thinking_message = None
        self._thinking_messages.clear()
        self._thinking_times.clear()
        self.status = "New chat"
        self.version += 1
        self.save()

    def refresh_models(self):
        if self.models_loading:
            return
        self.models_loading = True
        self.models_error = ""
        self.version += 1
        epoch = self._epoch
        context = RuntimeContext(self, self.state["provider"], self.settings, self.api_key, self.state.get("connection_id"), epoch)
        # A discovery process does not own this conversation's native session.
        context.emit = lambda *args, **kwargs: None

        def load():
            provider = None
            try:
                provider_class = provider_type(context.state["provider"], CodexProvider, ClaudeProvider)
                provider = getattr(self, "provider_factory", provider_class)(context, context.settings)
                models = provider.list_models()
                self.emit("models", {"models": models, "_epoch": epoch})
                codex_opening.prepare(self, epoch)  # The connection is ready: its first chat's opening, to fork.
            except Exception as error:
                self.emit("models", {"error_code": refusal_code(error), "error": self.redact(error), "models": [], "_epoch": epoch})
            finally:
                if provider:
                    provider.close()
        if not thread_start.started(threading.Thread(target=load, daemon=True, name="AngeloModelCatalog")):
            self.emit("models", {"error": "No thread could list the models; retry", "models": [], "_epoch": epoch})

    def set_options(self, **changes):
        pending_delivery.set_options(self, changes, stored_options, READ_ONLY_TOOLS)
        self.version += 1
        self.save()

    def start_voice(self, observation=None, device=None, *, recovery_evidence=None, backend="auto"):
        self.require_model_chat()
        self.apply_next_connection()
        if self.busy or (self._worker and self._worker.is_alive()):
            raise RuntimeError("Stop the current turn before starting voice")
        if is_endpoint(self.state["provider"]):   # Realtime voice is OpenAI's own interface, not a server's.
            raise RuntimeError("Voice isn't available on your organization's model endpoint. Select a personal Codex connection for voice.")
        if not self.state["provider"].startswith("codex_"):
            raise RuntimeError("Claude Code doesn't expose this Codex realtime voice interface. Select a Codex connection for voice.")
        if is_team(self.state["provider"]):
            # The Angelo gateway relays HTTP model calls; realtime voice isn't one of its routes.
            raise RuntimeError("Voice isn't available on team connections. Select a personal Codex connection for voice.")
        if self.document_invalid or getattr(self, "awaited_file", None) is not None:   # The composer's own sentence.
            raise RuntimeError(document_scene.refusal(self) or "Start a new chat for the current Angelo document")
        from .voice import availability
        unavailable = availability(backend=backend)
        if unavailable:
            raise RuntimeError(unavailable)
        self.turn_options = clean_options(self.state.get("options"))
        self._turn_route, self._turn_escalations, self._turn_mutated = None, 0, False  # Voice is never Auto-routed.
        self._initial_recovery_evidence = recovery_evidence or {}
        runtime_prewarm.release(self)  # Voice opens its own thread on its own process, never one started for text.
        self._begin_metrics()
        self._record_route()
        # Native UI supplies this main-thread factory. Failure preserves input
        # and prevents the provider from starting an uncheckpointed request.
        try:
            self._initial_request_checkpoint()
        except Exception:
            self._finish_metrics("failed")
            raise
        self.busy, self.cancelled = True, False
        self._delegations_this_turn, self._turn_rules = 0, self.rules   # Rules: a worker's chat too.
        self._turn_collaborators = [] if self.remote_executor is not None else list(self.collaborators)
        self._turn_history = list(self.state["messages"])
        self.store.seal(len(self.state["messages"]))  # The journal encodes this request's rows on each save.
        # Voice has no typed text to name objects in a continuation observation.
        self._turn_message, self._native_unsynced_from = "", None
        self.status, self.voice_status = "Starting voice", ui_text.n_("Connecting · microphone off")
        self._items.clear()
        self.version += 1

        def run():
            voice = None
            context = self.runtime_context()
            try:
                native_id = self._connect_runtime(context, voice=True)
                if self.cancelled:
                    return
                from .voice import NativeVoiceSession
                voice = NativeVoiceSession(self, self.provider, native_id, device, backend=backend)
                self.voice = voice
                context.voice = voice
                voice.start(json.dumps(observation or {}, separators=(",", ":")) + shared_context(
                    self._turn_history, 0, memory_context=self.task_memory_context()))
                while not voice.stopped.wait(0.2) and not self.cancelled:
                    pass
            except Exception as error:
                self.emit("message", {"role": "error", "text": self.redact(error), "i18n": getattr(error, "i18n", None)})
            finally:
                # Cut off subsequent delegation before closing the audio session.
                self.cancelled = True
                self.cancel_tools("Voice ended; no queued change was applied")
                if voice:
                    voice.stop()
                if self.provider:
                    self.provider.stop()
                self.voice = None
                context.voice = None
                self.emit("voice_status", {"text": "Microphone off"})
                self.emit("finished", {"status": "interrupted"})
        self._worker = threading.Thread(target=run, daemon=True, name="AngeloVoiceSession")
        if not thread_start.started(self._worker):   # No thread for voice (``thread_start``): it ends now, failed.
            self.voice_status = "Microphone off"
            self.emit("finished", {"status": "failed"})

    def send_voice_text(self, text):
        if self.state.get("next_route"):
            raise RuntimeError("Stop voice before sending to the newly selected connection")
        if not self.voice or self.voice.stopped.is_set() or not text.strip() or len(text) > 32000:
            raise RuntimeError("Wait for voice to connect, or stop voice before sending a text turn")
        if self.attachments:
            raise RuntimeError("Stop voice to send an image reference with a text turn")
        self.emit("message", {"role": "user", "text": text})
        def append():
            try:
                if self.voice:
                    self.voice.append_text(text)
            except Exception as error:
                self.emit("message", {"role": "error", "text": self.redact(error), "i18n": getattr(error, "i18n", None)})
        threading.Thread(target=append, daemon=True).start()

    def send(self, text, observation=None, *, recovery_evidence=None, host_request=None, host_kind=None, references=None, pending=(), submission=None, use_composer_choices=True, from_plan=False, consumes_draft=None):
        """Pending sends carry their own references; host_kind retains host/person classification."""
        if submission is not None:
            submission.before_start(self)
        self.require_model_turn(host_request)
        self.apply_next_connection()
        self.require_endpoint_admitted()   # An organization's server the account no longer admits: nothing starts.
        # The person's Enter holds a message instead (console.execute); this refuses any other caller. Not
        # ``turn_running``: a worker lane calls this with its own preparation marked (worker_routing.deliver).
        if self.busy or (self._worker and self._worker.is_alive()):
            raise RuntimeError(display_text.Text(ui_text.n_(
                "Angelo is still working on your last message. Wait for it, or press Stop.")))
        if self.document_invalid or getattr(self, "awaited_file", None) is not None:   # Its own file: document_identity.
            raise RuntimeError(document_scene.refusal(self) or display_text.Text(ui_text.n_("The document changed; start a new chat")))
        drafts, kind, persons = request_rows.sender(self, host_request, host_kind, references)
        if (not text.strip() and not drafts) or len(text) > 32000:
            raise ValueError(display_text.Text(ui_text.n_("Enter a message of 1-32000 characters")))
        # Validate snapshots on the caller thread, before consuming the draft.
        for reference in drafts:
            self.references.checked_path(reference)
        self.turn_attachments, self._host_request = [dict(r) for r in drafts], host_request and list(host_request)
        self._turn_takes_drafts = host_request is None and references is None and not getattr(self, "_external_task", False)
        self._turn_pending = list(pending)
        self._initial_recovery_evidence, self._request_kind, self._persons_send, self._from_plan = recovery_evidence or {}, kind, persons, bool(from_plan) and persons
        from . import chat_settings
        self._submitted_options = clean_options(self.state.get("options"))
        self._turn_classification = chat_settings.turn_classification(
            self, self._submitted_options, text=text, attachments=self.turn_attachments, observation=observation)
        images = sum(1 for r in self.turn_attachments if isinstance(r, dict) and str(r.get("mime") or "").startswith("image/"))
        self._turn_route = self._auto_route(
            self._submitted_options, complexity=self._turn_classification.complexity if self._turn_classification else None,
            images=images)
        self._turn_escalations, self._turn_mutated, self._turn_observation = 0, False, observation
        if self._persons_send and not pending:   # Held messages were spoken at hold, never again on restoration.
            self.person_spoke_at = time.monotonic()
        goal_loop.request_started(self, text, host_kind=kind, person=persons,
                                  use_composer_choices=use_composer_choices)
        with request_rows.draft_scope(self, persons=persons, pending=pending, submission=submission,
                                      use_composer_choices=use_composer_choices, consumes_draft=consumes_draft):
            self._start_turn(text, observation, user_row=True, submission=submission)
        if pending and self._request_metrics is not None:
            self._request_metrics.count("pending_sent", len(pending))   # Receipt-only (telemetry).

    def _start_turn(self, text, observation, *, user_row, submission=None):
        """One model request of the current user request: the first, or Auto's escalation."""
        options = dict(getattr(self, "_submitted_options", None) or clean_options(self.state.get("options")))
        if self._turn_route is not None:
            options["model"] = self._turn_route.model
        self._select_model_context(options["model"] or self.settings.get("model") or "")
        seed = self._rebase_context_if_due()
        prewarmed = runtime_prewarm.adopt(self)  # After both: either one closes the runtime a prewarm started.
        try:
            turn_runtime = runtime_kind(self.state["provider"])
        except ValueError:
            turn_runtime = "codex"
        from . import chat_settings
        self.turn_options = chat_settings.prepare_turn_options(self, options, turn_runtime, text=text, observation=observation)
        request_index = self._request_message_index
        self._begin_metrics(new_request=user_row)
        if user_row:
            self._send_submission = None
            if submission is not None:
                submission.bind(self)
        if prewarmed:
            self._request_metrics.count("runtime_prewarmed")
        if not user_row:
            self._request_message_index = request_index  # Checkpoint notes still belong to the user's row.
        self._record_route()
        if user_row:
            try:
                self._initial_request_checkpoint()
            except Exception:
                self._finish_metrics("failed")
                raise
        self.busy = True
        merge_framing.note_turn(self)   # The main view as this turn found it: a merge frames only a view left alone.
        self.cancelled = False
        self._delegations_this_turn, self._turn_rules = 0, self.rules   # Rules: a worker's chat too.
        self._turn_collaborators = [] if self.remote_executor is not None else list(self.collaborators)
        history = list(self.state["messages"])
        if not user_row and type(request_index) is int and request_index < len(history):
            # The prompt carries the request itself and its steers; the handoff must not repeat them.
            history = [row for index, row in enumerate(history) if index != request_index
                       and not (index > request_index and row.get("steer") is True)]
        self._turn_history = history
        self._turn_message, self._native_unsynced_from = text, None
        if user_row:
            self._request_text = text; on_turn_start(self, text)   # Auto re-run & macro/QA baseline hook.
        self._items.clear()
        self.thinking.clear()
        self._thinking_message = None
        self._thinking_messages.clear()
        self._thinking_times.clear()
        self.status = "Connecting" if self.provider is None else "Thinking"
        if user_row:
            self.store.seal(len(self.state["messages"]))  # The journal encodes this request's rows on each save.
            task = {**request_rows.request_fields(self), **crash_resume.opened(self)}   # Its kind; open (crash_resume).
            self.emit("message", {**task, "role": "user", "text": text or request_rows.IMAGE_ONLY_TEXT, "references": self.turn_attachments,
                                  "checkpoint": self.request_checkpoint, "provider": self.state["provider"],
                                  "checkpoint_scope": capture_scope(self._turn_checkpoint_policy),
                                  "connection_id": self.state.get("connection_id")})
            if getattr(self, "_turn_takes_drafts", True):   # What it took from the message box, and only that.
                del self.attachments[:len(self.turn_attachments)]
        prompt = text or request_rows.IMAGE_ONLY_TEXT
        self._pending_ledger, self._turn_delivered, self._turn_round_inputs = None, False, []
        self._turn_requests = 0 if user_row else getattr(self, "_turn_requests", 0)   # A re-run counts on (worker_facts).
        self._accepted_ledger = None
        self._turn_compacted, self._turn_context_facts = False, {}
        self._worker = threading.Thread(target=self._run, args=(prompt, observation, str(self.files.root), seed),
                                        daemon=True, name="AngeloAgentTurn")
        if not thread_start.started(self._worker):   # No thread for the turn (``thread_start``): ends unsent.
            self.emit("finished", {"status": "failed", "not_sent": True})   # Its message goes back to the box.

    def _rebase_context_if_due(self):
        """Between turns only: start a fresh native context once this one is large.

        Returns the rebase seed for the next message, or None. See context_rebase.
        """
        key = self.context_key()
        entry = self.state["runtime_sessions"].get(key, {})
        if entry.get("rebase_pending") and not self.state.get("native_id"):
            return context_rebase.seed(self.state["messages"], self.native_previews(), handoff=self.state.get("session_handoff"))
        tokens = context_rebase.measured(entry)
        if not context_rebase.controller_due(self):
            return None
        if self.provider:
            threading.Thread(target=self.provider.close, daemon=True).start()
        self.provider, self._runtime_context = None, None
        self._epoch += 1
        self.state.update(native_id=None, toolset_version=TOOLSET_VERSION)
        # remember_runtime drops rebase_pending once the new session has an ID.
        self.state["runtime_sessions"][key] = dict({"native_id": None, "synced_length": 0,
                                                    "toolset_version": TOOLSET_VERSION, "rebase_pending": True},
                                                   **({"model": entry["model"]} if entry.get("model") else {}))
        seed = context_rebase.seed(self.state["messages"], self.native_previews(), handoff=self.state.get("session_handoff"))
        self._append_row({"role": "system", **ui_text.notice("Started a fresh model context for this chat: the previous one reached about {tokens} tokens. "
            "The host carried over the task memory, your requests, recent results and open previews.", tokens=tokens), "context_rebase": {"previous_tokens": tokens}})
        self.version += 1
        return seed

    def _context_blocks(self, context, text, observation, workspace_root, seed):
        """Append this message's context blocks, as a delta where the context has them.

        Order: observation, workspace, task memory, shared-history handoff, background
        jobs, approval mode (approval_note), collaborators, the person's rules. See context_ledger for what a delta omits.
        """
        key = getattr(context, "context_key", None) or route_key(context.connection_id, context.state["provider"])
        saved = self.state["runtime_sessions"].get(key, {})
        native_id = context.state.get("native_id")
        has_context = native_id and context.state.get("toolset_version", 1) >= TOOLSET_VERSION
        start = saved.get("synced_length", 0) if has_context else 0
        # Text contexts get deltas and short identifiers; voice uses shared_context instead.
        codex = runtime_kind(context.state["provider"]) == "codex"
        deltas = has_context
        table = self._identifier_table(saved, native_id,
                                       first_toolset=identifiers.CODEX_FIRST_TOOLSET if codex else identifiers.FIRST_TOOLSET)
        self._identifiers, self._identifiers_route = table, key
        blocks = context_ledger.TurnBlocks(context_ledger.usable(saved.get("received"), native_id) if deltas else None,
                                           identifiers=table)
        messages = context.state["messages"]
        if observation is not None:
            observation = turn_context_delta.ensure_full_if_needed(observation, blocks.full, self)
            text += blocks.observation(observation, explained=context_ledger.own_commits(messages[start:]) if table else None)
        if workspace_root is not None and self.remote_executor is None:   # A worker chat has no file tools.
            text += blocks.workspace(workspace_root)
        if seed is not None:
            text += seed
        if seed is not None:
            start = context_rebase.handoff_start(messages)
        handoff_text, handoff_ids = handoff(messages, start, context_rebase.HANDOFF_LIMIT if seed is not None else 24000,
                                            identifiers=table, delta=not blocks.full)
        # Calls whose results this context already read: synced rows and this handoff.
        known = handoff_ids | {m.get("call_id") for m in messages[:start] if m.get("role") == "activity"}
        text += blocks.memory(self.state, self.document, handoff_ids=handoff_ids, known_ids=known,
                              receipts=seed is None)
        text += handoff_text
        text += worker_news.prompt_news(context)   # Untold finishes, named after the history; told once written.
        text += blocks.jobs(self.state["id"])
        text += approval_note.block(blocks, approval_note.mode_of(self.state.get("options"), self))   # Where it changed.
        text += blocks.collaborators(self._turn_collaborators)
        text += blocks.standing("rules", self._turn_rules, project_rules.NO_RULES)
        self._pending_ledger = {"route": key, "blocks": blocks, "native_id": None if blocks.full else native_id}
        return text

    @staticmethod
    def _identifier_table(saved, native_id, *, first_toolset=identifiers.FIRST_TOOLSET):
        """The short-identifier table for a text message to ``native_id``, or None.

        A context keeps its own table. A new context, or one that existed before
        short identifiers (an older toolset), starts a fresh one. A resumed
        short-identifier context whose table is missing or invalid gets None:
        its history may hold short handles whose numbering is lost, so it sees
        and accepts only long forms rather than risk re-numbering them.
        """
        table = identifiers.IdentifierTable.load(saved.get("identifiers"), native_id) if native_id else None
        if table is not None:
            return table
        if not native_id or int(saved.get("toolset_version", 1)) < first_toolset:
            return identifiers.IdentifierTable()
        return None

    def resolve_call(self, name, arguments, *, step=None):
        """Model-submitted short identifiers, resolved (identifiers.expand_call); ``step``: model_steps."""
        self.recovery_barrier.check(name, arguments, step=step)
        arguments = script_store.expand(self, name, arguments)  # A script's base and edits, built into its code.
        expanded = identifiers.expand_call(name, arguments, self._identifiers)
        self.recovery_barrier.check(name, expanded, step=step)
        return expanded

    def compact_identifiers(self, value):
        """A model-bound value with this context's short identifiers (unchanged without a table)."""
        table = self._identifiers
        return value if table is None else table.compact(value)

    def compact_observation(self, observation):
        """A later round's observation in this context's compact form.

        After this turn's message carried an observation, a continuation gets
        only what changed since then: ``{"unchanged": true}`` or a delta (as in
        ``context_ledger.TurnBlocks``), and the turn's pending ledger moves to
        it. Otherwise (no turn context was sent) the compact whole observation.
        """
        table = self._identifiers
        if table is None or not isinstance(observation, dict) or observation.get("error"):
            return observation
        pending = self._pending_ledger
        blocks = pending.get("blocks") if isinstance(pending, dict) else None
        if blocks is None or "observation" not in blocks.after:
            return context_ledger.compact_observation(observation, table)
        kind, value = blocks.continue_observation(observation)
        if kind == "unchanged":
            return {"unchanged": True}
        return value

    def _commit_identifiers(self):
        """Persist the turn's table with its native context, whatever the turn's outcome.

        Numbers handed out are never taken back: a message the runtime may have
        recorded keeps its short handles' meaning even if the turn failed.
        """
        table, key = self._identifiers, self._identifiers_route
        native_id = self.state.get("native_id")
        entry = self.state["runtime_sessions"].get(key) if key is not None else None
        if table is None or entry is None or not native_id or entry.get("native_id") not in (None, native_id):
            return
        table.native_id = native_id
        entry["identifiers"] = table.to_dict(native_id)

    def _commit_ledger(self, status="completed"):
        """End of turn (main thread): keep what the native context now holds.

        A message the provider never accepted, or a turn the user stopped
        (the runtime may not have recorded the message), leaves the earlier
        ledger as it was, so changed blocks are sent again. A shrunken prompt
        (runtime compaction) or a different native ID drops the ledger, so the
        next message is complete.
        """
        self._commit_identifiers()
        pending, self._accepted_ledger = self._accepted_ledger, None
        self._pending_ledger = None
        rounds, self._turn_round_inputs = self._turn_round_inputs, []
        delivered, self._turn_delivered = self._turn_delivered, False
        compacted, self._turn_compacted = self._turn_compacted, False
        facts, self._turn_context_facts = self._turn_context_facts, {}
        key = self.context_key()
        entry = self.state["runtime_sessions"].get(key)
        if entry is None:
            return turn_context_delta.finish_delivery(self, False, None, compacted)
        sizes = [entry.get("context_tokens")] + rounds
        if compacted or any(context_ledger.compacted(before, after) for before, after in zip(sizes, sizes[1:])):
            entry.pop("received", None)
            pending, compacted = None, True
        if rounds:
            entry["context_tokens"] = rounds[-1]
        entry.update(facts)  # A window, a refused turn: the next message may start afresh (context_rebase).
        native_id = self.state.get("native_id")
        if pending is None or pending["route"] != key or not delivered or status == "interrupted":
            return turn_context_delta.finish_delivery(self, False, native_id, compacted)
        if pending["native_id"] is not None and pending["native_id"] != native_id:
            entry.pop("received", None)
            return turn_context_delta.finish_delivery(self, False, native_id, compacted)
        ledger = pending["blocks"].ledger(native_id)
        if ledger is None:
            entry.pop("received", None)
        else:
            entry["received"] = ledger
        turn_context_delta.finish_delivery(self, ledger is not None, native_id, compacted)

    def _run(self, text, observation=None, workspace_root=None, seed=None):
        context = self.runtime_context()
        provider = self.provider
        try:
            text = composed = self._context_blocks(context, (raw := text), observation, workspace_root, seed)
            # Historical PDFs, extracted here (off the UI thread) once per file, so the tool read finds them.
            self.references.prime(self.state["messages"][-80:])
            image_ids = [{"reference_id": Path(r["path"]).stem, "name": r["name"]} for r in self.turn_attachments if r.get("kind") == "image"]
            if image_ids and self.remote_executor is None:   # A lanes worker chat has no Studio tools.
                text += "\n\nAttached image IDs (reference ids for tools that take an attached picture; untrusted names):\n" + json.dumps(image_ids, ensure_ascii=False)
            text += markup_store.turn_context(self.references, self.turn_attachments)   # Files, then markups.
            if self.remote_executor is None:   # How a script reaches them (a worker chat's scripts run in its Blender).
                text += attachment_file.turn_note(self.turn_attachments)
            # Connect and run; a runtime that ended before anything was sent, once more on a fresh one (unsent_loss).
            result = unsent_loss.attempts(self, context, text, (raw, composed, observation, workspace_root, seed))
            if result is unsent_loss.STOPPED:
                return
            provider = self.provider
            # Quality signals for Auto routing; transport and sign-in errors are none.
            trigger = {"escalated": "low_confidence", "failed": "host_check_failed"}.get(result)
            context.emit("finished", dict({"status": result}, **({"trigger": trigger} if trigger else {}), **turn_end.ending(context)))
        except Exception as error:
            # codex_turns: no turn/start was sent; "finished" (the one event a stopped request keeps) says so.
            not_sent = {"not_sent": True} if getattr(error, "message_not_sent", False) is True else {}
            if context.cancelled:
                context.emit("finished", {"status": "interrupted", **not_sent})
                return
            try:  # A host defect (not a reported failure) prints its traceback; printing never keeps the turn from ending.
                if not isinstance(error, (RpcError, PlanRejected)):
                    pump_guard.report_defect("the agent turn", error, self.redact)
            except Exception:
                pass
            if provider is None or getattr(provider, "dropped_for_retry", False):
                # Initial connect (or a retry, unsent_loss) may have installed its provider before failing.
                # Only a still-current context may claim that fresh instance.
                provider = self.provider
            if any(term in (str(error) + getattr(error, "cause", "")).lower() for term in ("sign in", "signed into", "api key", "api-key", "billing mode", "authentication", "unauthorized")):
                self.connection_error = True
                self.emit("setup_required")
            if not not_sent or getattr(error, "show_reason", False) is True:
                context.emit("message", {"role": "error", "text": self.redact(error), "i18n": getattr(error, "i18n", None)})
            context.emit("finished", dict({"status": "failed", **not_sent},
                                          **({"trigger": "plan_rejected"} if isinstance(error, PlanRejected) else {})))
            # A refusal that changed nothing (``keep_runtime``: a thinking level the session lacks) keeps its runtime.
            if provider is not None and self.provider is provider and not context.cancelled \
                    and getattr(error, "keep_runtime", False) is not True:
                provider.close()
                if self.provider is provider:
                    self.provider = None

    def pump_events(self):
        metrics, started = self._request_metrics, time.monotonic()
        self._pump_started = started  # A turn finishing in this section records it (``finished`` below).
        try:
            event_queue.flush(self)   # What a long main-thread call left held joins the queue first.
            return self._pump_events()
        finally:
            request_submissions.settle(self)
            self._main_thread_block(metrics, started)

    def _pump_events(self):
        # Provider workers never touch bpy; poll their app-owned receipts here.
        pending_delivery.sweep_folder_admissions(self)
        pending_delivery.sweep_delegates(self)
        for identity, job in list(self.media_jobs.items()) if not edit_tool_hold.running() else ():   # A result lands in the scene.
            if self.media_jobs.get(identity) is not job:
                continue
            call = self.pending.get(identity)
            if call is None:
                job.cancel()
                self.media_jobs.pop(identity, None)
                continue
            if self._end_closed_delivery(call):
                continue
            if self.expire_tool(call):
                continue
            try:
                result = job.poll()
            except Exception:
                if call.name != pending_delivery.TEAM_IMPORT:
                    job.cancel()
                result = {"error_code": 'UNKNOWN', "error": "Studio monitoring failed; output/task retained. Inspect the library before retrying", "asset_id": job.asset_id}
            if result is None and job.asset_id:
                service = getattr(self, "media_service", None)
                asset = service.library.assets.get(job.asset_id) if service else None
                if asset and getattr(job, "last_progress", None) != asset.get("progress"):
                    job.last_progress = asset.get("progress")
                    self.emit("activity", {"id": identity, "status": "running", "result": {"asset_id": job.asset_id,
                        "status": asset.get("status"), "progress": asset.get("progress"), "account": call.usage_label}})
            if result is not None and self.media_jobs.get(identity) is job:
                if call.name != pending_delivery.TEAM_IMPORT:
                    self.media_jobs.pop(identity)
                self.finish_tool(call, result)
        changed = durable = False
        # Rows change only under self.lock, which a provider thread's admission save holds (_journal_tool),
        # so no save serializes a row mid-change. Result delivery and checkpoint captures stay outside it.
        for _ in range(256):
            try:
                kind, data = edit_tool_hold.next_event(self)   # A held checkpoint event first (edit_tool_hold.defers).
            except queue.Empty:
                break
            if edit_tool_hold.defers(self, kind, data):   # It would snapshot the document under the person's tool.
                break
            if (data.get("_epoch", self._epoch) != self._epoch
                    or data.get("_generation", self._request_generation) != self._request_generation):
                continue
            changed, durable = True, durable or (kind not in DISPLAY_EVENTS and not data.get("plan_reply"))
            if reply_overlay.update(self, kind, data):  # A streaming plan reply: drawn, never stored (reply_overlay).
                continue
            if script_overlay.update(self, kind, data):  # A script being written: drawn, never stored (script_overlay).
                continue
            if kind == "delegate_finished":
                call = self.pending.get(data["call_id"])
                if call is not None and call is data.get("_call"):
                    if call.name == attachment_file.TOOL:
                        attachment_folder.finish(self, call, data["result"])
                    else:
                        self.delegate_jobs.pop(call.id, None)
                        self.finish_tool(call, data["result"])
                continue
            if kind == "message":
                message = message_time.stamp(ui_text.attach_recipe({"role": data["role"], "text": self.redact(data["text"])}, data, self.redact), data)
                if data.get("references"):
                    message["references"] = data["references"]
                if data.get("checkpoint"):
                    message["checkpoint"] = data["checkpoint"]
                elif self.voice and data["role"] == "user" and self.checkpoint_factory:
                    self._initial_request_checkpoint()
                    if self.request_checkpoint:
                        message["checkpoint"] = self.request_checkpoint
                    message["checkpoint_scope"] = capture_scope(self._turn_checkpoint_policy)
                if data.get("checkpoint_scope"):
                    message["checkpoint_scope"] = data["checkpoint_scope"]
                if data["role"] == "user":   # A connected app's request (its client), Angelo's own (its parts).
                    message.update(request_rows.kept_fields(data))
                if data.get("request_kind") == "native_preview_accept" and data["role"] == "user":
                    message["request_kind"] = "native_preview_accept"
                    message["preview_id"] = data.get("preview_id")
                    message["native_call_id"] = data.get("call_id")
                if data.get("restore_checkpoint"):
                    message["restore_checkpoint"] = data["restore_checkpoint"]
                message.update(stopped_request.kept_fields(data, self.redact))   # Flags; a stopped request's facts.
                for key in ("connection_id", "provider", "context_folder_id"):   # A folder card keeps its folder.
                    if data.get(key):
                        message[key] = data[key]
                with self.lock:
                    index = self._activities.get(data.get("call_id")) if message.get("request_kind") == "native_preview_accept" else None
                    if (type(index) is int and 0 <= index < len(self.state["messages"])
                            and self.state["messages"][index].get("call_id") == data.get("call_id")):
                        self._insert_request_message(index, message)
                    else:
                        index = len(self.state["messages"])
                        self.state["messages"].append(message)
                if data["role"] == "user" and self.busy:
                    self._request_message_index = index
                    request_submissions.admit(self)
            elif kind in {"delta", "message_complete"}:
                if self._request_metrics and data.get("text"):
                    self._request_metrics.mark("first_text_ms")
                    self.timings.update(self._request_metrics.snapshot()["phases"])
                item = data["item"]
                with self.lock:
                    if item not in self._items and (kind == "delta" or data.get("text")):
                        self._items[item] = len(self.state["messages"])
                        self.state["messages"].append({"role": "assistant", "text": "", "sent_at": message_time.event_time(data)})
                    # An edit plan without a reply adds no empty chat row; its results and verified summary follow.
                    message = self.state["messages"][self._items[item]] if item in self._items else {}
                    for key in ("connection_id", "provider"):
                        if data.get(key):
                            message[key] = data[key]
                    if kind == "delta":  # Redacted whole: a key split across fragments is never stored.
                        message["text"] = self._redacted_text(message["text"], message["text"] + data["text"])
                    elif data["text"]:
                        message["text"], message["sent_at"] = self._redacted_text(message.get("text", ""), data["text"]), message_time.event_time(data)
                    if item in self._items:
                        self._touched(self._items[item])
                if type(data.get("plan_operations")) is bool:
                    # A Claude plan's results reach its native session only in the prompt of a later round, which
                    # supersedes this mark. If the turn ends first (host summary, failure or Stop), the next
                    # turn's handoff starts at this plan's rows.
                    self._native_unsynced_from = len(self.state["messages"]) if data["plan_operations"] else None
            elif kind == "native_session":
                self.connection_error = False
                self.state["native_id"] = data["id"]
                self.state["toolset_version"] = data.get("toolset_version", self.state["toolset_version"])
                if data.get("model"):
                    self.state["model"] = data["model"]
                self.remember_runtime()
                if data.get("forked"):  # A prediction fork of a warm base (context_rebase).
                    self.state["runtime_sessions"][self.context_key()]["forked"] = True
            elif kind == "status":  # Redacted: a plan's names and steps are the model's (plan_progress).
                self.status = self.redact(data["text"])
            elif kind == "models":
                self.models = data.get("models", [])
                self.models_loading = False
                self.models_error = data.get("error", "")
                model = selected_model(self)
                if not self._next_binding and not self.models_error and model and not model["fast_tier"] and clean_options(self.state.get("options"))["fast"]:
                    self.set_options(fast=False)
                    with self.lock:
                        self.state["messages"].append({"role": "system", **ui_text.notice("Fast mode is no longer available for this model. It was turned off for future requests.")})
            elif kind == "voice_status":
                self.voice_status = data["text"]
                if self.voice and self.voice.ready.is_set() and not self.voice.stopped.is_set():
                    self.status = "Voice active"
            elif kind == "voice_request" and self.checkpoint_factory:
                self._initial_request_checkpoint()
                with self.lock:
                    messages = self.state["messages"]
                    index = next((i for i in reversed(range(len(messages))) if request_rows.starts_request(messages[i])), None)
                    if index is not None:
                        checkpoint = {"checkpoint": self.request_checkpoint} if self.request_checkpoint else {}
                        self._change_row(index, **checkpoint, checkpoint_scope=capture_scope(self._turn_checkpoint_policy))
            elif kind == "request_checkpoint":
                index = data.get("message_index")
                with self.lock:
                    if (data.get("generation") == self._request_generation and type(index) is int
                            and 0 <= index < len(self.state["messages"]) and self.state["messages"][index].get("role") == "user"):
                        self._change_row(index, checkpoint=data["id"],
                                         checkpoint_scope=data.get("scope", "before_request"))
            elif kind in {"thinking", "thinking_started", "thinking_completed"}:
                item = data.get("item", "thinking")
                with self.lock:
                    if item not in self._thinking_messages:
                        self._thinking_messages[item] = len(self.state["messages"])
                        self._thinking_times[item] = data.get("time", time.perf_counter())
                        self.state["messages"].append({"role": "thinking", "text": "", "status": "running", "duration_ms": 0})
                    message = self.state["messages"][self._thinking_messages[item]]
                    if kind == "thinking":
                        previous = self.thinking.get(item, "")  # Redacted joined: a key split across fragments.
                        message["text"] = self.thinking[item] = self._redacted_text(previous, previous + data.get("text", ""))[-16000:]
                        self.status = plan_progress.thinking_status(  # The live row names its title, or Claude's
                            self.status, message["text"], prose=item.startswith("claude-thinking/"))  # last sentence.
                    if kind == "thinking_completed":
                        message.update(status="completed", duration_ms=round((data.get("time", time.perf_counter()) - self._thinking_times[item]) * 1000))
                    self._touched(self._thinking_messages[item])
            elif kind == "steer_shown":   # The person's message read mid-turn: its own row, never the request's.
                chat_pending.show_steer(self, data)
            elif kind == "activity":  # Its row holds no key: stored, saved, handed off and drawn redacted.
                activity_rows.store(self, data)
            elif kind == "setup_required":
                self.setup_required = True
            elif kind == "finished":
                self.busy = False
                turn_end.end_turn_calls(self, data)   # First: a step it stopped is the turn's own (its rail report, its model).
                self.turn_outcome = (data.get("status"), bool(self.cancelled), data.get("not_sent") is True, len(self.state["messages"]))  # Read once, never rewritten by later actions.
                retry_unsent = (data.get("not_sent") is True and request_submissions.not_sent(
                    self, RuntimeError(display_text.Text(ui_text.n_("Your message wasn't sent. Send it again when you're ready.")))))
                if data.get("not_sent") is not True:
                    request_submissions.finished(self)
                with self.lock:
                    anchor = self._request_message_index  # "Worked for 1m 58s" under the turn (chat_rows.worked).
                    started = live_progress.started(self)
                    if (started is not None and type(anchor) is int and 0 <= anchor < len(self.state["messages"])
                            and self.state["messages"][anchor].get("role") == "user"):
                        self._change_row(anchor, worked_ms=round((time.monotonic() - started) * 1000))
                    if data.get("not_sent") is True and request_rows.persons_send(self) and not retry_unsent:  # The person's.
                        self.state["messages"].append({"role": "system", **ui_text.notice("Your message wasn't sent. Send it again when you're ready.")})
                        if self._turn_pending and not self._turn_escalations:   # Never read: back on their bubbles.
                            self.inbox.restore(self._turn_pending, "not_started")
                        else:
                            self.unsent_draft = self._request_text if self._turn_escalations else self._turn_message
                            if not self.attachments:
                                self.attachments = [dict(reference) for reference in self.turn_attachments]
                    for item, index in self._thinking_messages.items():
                        if self.state["messages"][index].get("status") == "running":
                            self._change_row(index, status="completed", duration_ms=round((time.perf_counter() - self._thinking_times[item]) * 1000))
                self.thinking.clear()
                self.status = data["status"].title()
                metrics = self._request_metrics
                if metrics:
                    metrics.mark("total_ms")  # The turn ends here; persisting it below is not turn time.
                if self.state.get("native_id"):
                    self._model_request_ends[self.context_key()] = (self.state["native_id"], time.monotonic())
                unsynced, self._native_unsynced_from = self._native_unsynced_from, None
                self.remember_runtime(len(self.state["messages"]) if unsynced is None else unsynced)
                self._commit_ledger(data["status"])
                save_observed_state(self, compact_if_due=True)  # Between requests (SessionStore.compact_if_due).
                # This pump section, the turn's synchronous persistence included, is its last main-thread block.
                if self._pump_started is not None:
                    self._main_thread_block(metrics, self._pump_started)
                self._finish_metrics(data["status"])
                self._after_turn(data)
                chat_pending.turn_ended(self, data.get("status"), cancelled=bool(self.cancelled),
                                        not_sent=data.get("not_sent") is True)
        if changed:
            self.version += 1
        save_if_owed(self, changed and durable)   # A durable change the save throttle skips is owed, never dropped.
        if self.inbox.version != getattr(self, "_pending_saved", None):
            chat_pending.save(self)   # Its pending messages' file (steering): written when they changed.
            self.version += 1   # And the tray redraws: a provider thread may have changed them.
        return changed

    request_tool = pending_delivery.request_tool

    def _admit_tool_request(self, call_id, name, arguments, callback, *, answer, enqueue, request_fence,
                            delivery_owner, parent_call, result_observer, model_step=None):
        """Keep admitted callbacks raw; ``answer`` collects only refusals and completed-result replays."""
        with self.lock:
            admitted_fence = request_fence if request_fence is not None else RequestFence.capture(self)
            if not isinstance(admitted_fence, RequestFence) or not admitted_fence.matches(self):
                answer({"error_code": "OWNERSHIP", "error": "This native request no longer owns the active turn"})
                return
            if delivery_owner is not None and (not isinstance(delivery_owner, DeliveryOwner)
                                               or not delivery_owner.current(self)):
                answer({"error_code": "OWNERSHIP", "error": "This tool delivery ended; no work was admitted"})
                return
            if parent_call is not None and self.pending.get(parent_call.id) is not parent_call:
                answer({"error_code": "OWNERSHIP", "error": "The delegated consultation no longer owns this call"})
                return
            admitted_document, admitted_session = self.document, self.state["id"]
            metrics = self._request_metrics
        if (type(call_id) not in {str, int} or type(call_id) is int and call_id.bit_length() > 128
                or type(call_id) is str and (not call_id or len(call_id) > 1024
                    or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in call_id))):
            answer({"error_code": 'VALIDATION', "error": "Use a bounded printable native invocation identifier"})
            return
        try:
            resolved = self.resolve_call(name, arguments, step=model_step)
            arguments = validate_call(name, resolved)   # Nothing holds a valid call back: a script goes to approval.
            submitted_digest = program_completion.submitted_digest(resolved)
        except ValueError as error:
            if metrics:
                metrics.count("invalid_calls")
            rejection = error_result(error)
            if refusal_code(error) == "UNKNOWN":
                rejection["error_code"] = "VALIDATION"
            try:
                # A call using a deferred kind or check gets its exact schema back.
                schemas = deferred_schemas(name, arguments)
            except Exception:  # Untrusted, possibly malformed arguments: the error alone still stands.
                schemas = {}
            if schemas: rejection["exact_schemas"] = schemas
            agent_catalog_ux.attach_recovery_hint(rejection, name, arguments, error)
            answer(rejection)
            return
        key = admitted_session + "/" + str(call_id)
        try:
            digest = hashlib.sha256(json.dumps({"tool": name, "arguments": arguments}, sort_keys=True,
                                               ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")).hexdigest()
        except (ValueError, TypeError, UnicodeError, OverflowError):
            answer({"error_code": 'VALIDATION', "error": "Invocation arguments must be finite JSON with valid UTF-8; no work was admitted"})
            return
        folder = name == attachment_file.TOOL and "path" in arguments
        protected_call = not agent_catalog_ux.is_read_only_tool_call(name, arguments, READ_ONLY_TOOLS) or name in ASKS_THOUGH_READ_ONLY
        categories = fallback_categories(arguments["code"]) if name == "angelo_execute_python" else None  # Outside the lock: never delays the UI.
        with self.lock:
            if not admitted_fence.matches(self) or self.cancelled or self.state["id"] != admitted_session:
                answer({"error_code": "OWNERSHIP", "error": "This native request no longer owns the active turn"})
                return
            check = self._folder_admissions.get(key)
            if check is not None and check.settled:
                answer(attachment_folder.problem("CANCELLED", "The previous folder check is still closing; use a new invocation"))
                return
            duplicate = check.call if check is not None else self.pending.get(key)
            if duplicate is not None:
                refusal = pending_delivery.join_call(duplicate, digest, callback, submitted_digest, delivery_owner, parent_call)
                if refusal is not None:
                    answer(refusal)
                return
            try:
                protected_duplicate = check_invocation(self.state, key, digest, repr(admitted_document), read_only=not protected_call)
            except InvocationGuardError as error:
                if metrics:
                    metrics.count("rejections")
                answer({"error_code": refusal_code(error), "error": str(error)})
                return
            if key in self.state["results"]:
                previous = self.state["results"][key]
                if previous.get("invocation_digest", digest) != digest:
                    answer({"error_code": 'OWNERSHIP', "error": "A tool invocation ID cannot be reused with different operations or arguments"})
                elif previous["document"] != repr(admitted_document):
                    answer({"error_code": 'STALE_CONTEXT', "error": "This call belongs to an earlier document instance; inspect the scene"})
                else:
                    answer(dict(owned(previous["result"]), replayed=True))   # Its own copy (owned_values).
                    if metrics:
                        metrics.count("replays")
                return
            if protected_duplicate:
                if metrics:
                    metrics.count("replays")
                answer({"error_code": 'OWNERSHIP', "error": "This mutation invocation was already admitted; its detailed result was pruned. No operation was repeated. Inspect the current document; do not automatically retry.",
                          "replayed": True, "result_omitted": True})
                return
            # Guard lookup may yield while the UI begins a new request. Never
            # relabel this old delivery with mutable current host authority.
            if (not admitted_fence.matches(self) or self.state["id"] != admitted_session
                    or self.document != admitted_document
                    or delivery_owner is not None and not delivery_owner.current(self)
                    or parent_call is not None and self.pending.get(parent_call.id) is not parent_call):
                answer({"error_code": "OWNERSHIP", "error": "This native request no longer owns the active turn; no work was admitted"})
                return
            if not self.busy or self.cancelled or self.document_invalid or admitted_document is None:
                if metrics:
                    metrics.count("rejections")
                answer({"error_code": 'OWNERSHIP', "error": "No active turn bound to this Blender document"})
                return
            if folder and coach_controls.is_read_only(self):
                answer(attachment_folder.problem("READ_ONLY", coach_controls.read_only_error(self, attachment_folder.READ_ONLY)))
                return
            if folder and (context_folder_host.worker_chat(self) or self.store is None):
                answer(attachment_folder.problem("UNSUPPORTED", "This chat has no attached folders; nothing was brought in"))
                return
            if len(self.pending) + len(self._folder_admissions) >= self.tools.maxsize:
                if metrics:
                    metrics.count("rejections")
                answer({"error_code": 'LIMIT_EXCEEDED', "error": "Too many pending Blender operations; wait for the admitted calls to finish"})
                return
            queued_at = time.monotonic()
            call = ToolCall(key, name, arguments, admitted_document, [callback], epoch=admitted_fence.epoch,
                            generation=admitted_fence.generation, invocation_digest=digest, chat_id=admitted_session,
                            submitted_arguments_digests=(submitted_digest,), metrics=metrics,
                            delivery_owner=delivery_owner, parent_call=parent_call, result_observer=result_observer,
                            script_consent=self.admission_script_consent(), model_step=model_step,
                            queued_at=queued_at, expires=queued_at + tool_seconds(name))
            if folder:
                check = self._folder_admissions[key] = attachment_folder.FolderAdmission(self, call, admitted_fence, enqueue)
            else:
                if name == attachment_file.TOOL:
                    label, _ = attachment_file.card_target(self, arguments)
                    call.target_labels = {"file": label}
                completion, admitted = pending_delivery.publish(self, call, admitted_fence, enqueue, protected_call, categories)
        if folder:
            check.start()
        elif completion is not None:
            if admitted:
                self.finish_tool(call, completion)
            else:
                answer(completion)

    def request_continuation_observation(self, callback, *, request_fence=None):
        """Queue a Claude continuation round's bounded observation.

        The UI pump builds it on the main thread with the turn-context builder,
        without acknowledging the change feed: the planning boundary remains the
        user's message. Stop, a document change or turn end answers with an error.
        """
        with self.lock:
            fence = request_fence if request_fence is not None else RequestFence.capture(self)
            if (not isinstance(fence, RequestFence) or not fence.matches(self) or self.cancelled or not self.busy
                    or len(self._observation_requests) >= 4):
                callback({"error_code": 'OWNERSHIP', "error": "This native request no longer owns the active turn"})
                return
            self._observation_requests.append((fence, guard_work.work(callback)))   # Run only as made (guard_work).
        from . import main_wake
        main_wake.wake()

    def _answer_observation_request(self, executor, document):
        """One queued continuation observation, built on the UI thread."""
        fence, callback = self._observation_requests.pop(0)
        if (not fence.matches(self) or self.cancelled or self.document != document or self.document_invalid
                or getattr(executor, "window", None) is None):
            guard_work.run(callback, {"error_code": 'CANCELLED', "error": "Document changed or turn stopped; no observation was built"})
            return
        started = time.monotonic()
        try:
            from . import turn_context
            turn = getattr(executor, "prepare_turn", turn_context.prepare)(executor.window, self.state["id"], message=self._turn_message)
            result = self.recovery_barrier.read(None, turn.recovery_evidence, turn.observation)
        except Exception as error:
            # Optional evidence: the model can still observe through its tools.
            result = {"error_code": 'UNKNOWN', "error": "The continuation observation failed (" + type(error).__name__ + "); observe with a scene tool"}
        finally:
            self._main_thread_block(self._request_metrics, started)
        guard_work.run(callback, result)

    _journal_tool = journal_tool  # tool_finalization: the strict start-phase records.

    @property
    def has_dispatchable_tools(self):   # Deferred cleanup always; nothing else while its scene is not shown (hold).
        return bool(self._native_cleanup) and not getattr(self, "_tool_held", None) or not (getattr(self, "_held", False) or getattr(self, "_tool_held", None)) and (bool(self.native_jobs) or bool(
            self._observation_requests)
                or any(call.authorized and call.staging for call in list(self.pending.values()))
                or not self.tools.empty() or (
            any(merge_hold.resumable(self, call) or edit_tool_hold.resumable(self, call)
                or call.approval and not call.executing and not getattr(call, "folder_executor", None)
                and not call.recovery_review and not call.merge_waits
                and (self._automatic_script(call) or self._auto_bounded(call)) for call in list(self.pending.values()))))

    def _auto_bounded(self, call, mode=None):
        """Auto runs this bounded edit without a card: its rule's reason code is None (``auto_reasons``, whose codes
        also choose the card's line saying why it asks)."""
        return auto_reasons.bounded_reason(self, call, mode) is None

    def _end_closed_delivery(self, call):
        return pending_delivery.end_closed_delivery(self, call)

    def expire_tool(self, call):
        """Reject stale queued work and clicks before any preparation/execution."""
        if (self.pending.get(call.id) is not call or call.committing and (call.native_preparation is None or call.mutation_started)
                or (not expired(self, call) and not call.revoked)):
            return False
        if pending_delivery.deferred_import(call):
            if call.mutation_started:
                return False
            if pending_delivery.settle_revoked(self, call):
                return True
        elif call.id in self.media_jobs and pending_delivery.expire_media_job(self, call):
            return True   # Its own result, or what stands (pending_delivery.expire_media_job).
        if not pending_delivery.deferred_import(call) and call.id in self.delegate_jobs:
            self.delegate_jobs.pop(call.id).cancel()
        self.finish_tool(call, {"error_code": ("CANCELLED" if call.revoked else "EXPIRED"), "error": call.revoked or merge_hold.expired(call) or "Blender operation/approval expired", ("revoked" if call.revoked else "expired"): True})
        return True

    def _tool_available(self, call, document):
        if self.pending.get(call.id) is not call or self.expire_tool(call) or self._end_closed_delivery(call):
            return False
        if (call.document != document or self.document_invalid or not self.busy or self.cancelled
                or call.epoch != self._epoch or call.generation != self._request_generation or self._closing):
            self.finish_tool(call, {"error": "Document changed or turn stopped", "error_code": "CANCELLED"})
            return False
        try:
            call.recovery_review = self.recovery_barrier.check(call.name, call.arguments, step=call.model_step)
            evidence = self.recovery_barrier.description() if call.recovery_review else None
            # Preserve the immutable review identity when the detached facts are unchanged.
            if evidence != call.recovery_evidence:
                call.recovery_evidence = evidence
        except RefusalError as error:
            self.finish_tool(call, error_result(error, scene_changed=False))
            return False
        return True

    def pump_tools(self, executor, document, apply_mutation=None, budget=None, commit_mutation=None):
        executor, document = bound_target(self, executor, document)  # A worker Blender's chat: its own (worker_routing).
        metrics, started = self._request_metrics, time.monotonic()
        try:
            return self._pump_tools(executor, document, apply_mutation, budget, commit_mutation)
        finally:
            self._main_thread_block(metrics, started)

    def _pump_tools(self, executor, document, apply_mutation, budget, commit_mutation):
        executor.studio_context = self
        self.set_document(document)
        self._held = document_scene.hold(self, document)
        tool_held = approval_wait.after_holds(self, edit_tool_hold.hold(self, self._held))   # A card being read keeps its time.
        pending_delivery.hold_folder_calls(self, self._held or tool_held)
        budget = budget or ToolDispatchBudget()
        if self._held:   # Its scene is not shown: its work waits, never runs on another, and keeps no writer another
            pending_delivery.retire_native_cleanup(self, budget)   # chat waits for (R4-M-1); a stopped stage still
            return document_scene.yield_writer(self)   # retires, whatever scene is shown (break-it R5-M-1).
        if tool_held:
            return
        if self._observation_requests and not budget.exhausted:
            budget.admissions += 1
            budget.executions += 1
            self._answer_observation_request(executor, document)
            return
        self._pump_native_jobs(executor, document, budget, commit_mutation)
        if budget.exhausted:
            return
        # Previously prepared approvals take precedence over newly produced calls, so switching to Auto cannot
        # starve behind a continuous stream. request_tool bounds the entire pending set, not only the input queue.
        for call in list(self.pending.values()):
            if budget.exhausted:
                return
            if expired(self, call) or call.revoked:
                budget.admissions += 1
                self.expire_tool(call)
            elif merge_hold.resume(self, call, document, apply_mutation, budget) or edit_tool_hold.resume(self, call, executor, document, apply_mutation, budget):   # Stopped at its run.
                return
            elif (call.approval and not call.executing and not getattr(call, "folder_executor", None)
                  and not call.recovery_review and not call.merge_waits and apply_mutation
                  and (self._automatic_script(call) or self._auto_bounded(call))):
                budget.admissions += 1
                if not self._tool_available(call, document):
                    continue
                call.automatic, call.consent_kind = True, self.script_consent_kind(call) or ""
                if self._approve_automatically(call, executor, document):
                    self._pump_native_jobs(executor, document, budget, commit_mutation)
                else:
                    budget.executions += 1
                    apply_mutation(call)
                return
        # Snapshot the queue length. Provider callbacks may enqueue another operation while an earlier one finishes;
        # that work belongs to a later UI tick and must never turn this loop into an unbounded producer drain.
        queued = self.tools.qsize()
        for _ in range(queued):
            if budget.exhausted:
                return
            try:
                call = self.tools.get_nowait()
            except queue.Empty:
                break
            budget.admissions += 1
            if self.pending.get(call.id) is not call or call.authorized and call.staging:
                continue
            call.dispatch_wait_ms = round((time.monotonic() - call.queued_at) * 1000, 3)
            if call.metrics:
                call.metrics.add("queued_wait_ms", max(0, call.dispatch_wait_ms))
            if not self._tool_available(call, document):
                continue
            if call.name == "angelo_delegate":
                # Read-only, but separate account usage must be user-approved.
                try:
                    if not self.delegation_resolver or self._delegations_this_turn >= 2:
                        raise RuntimeError("No further collaborator consultations are available in this request")
                    binding = self.delegation_resolver(call.arguments["connection_id"])
                    if not self._tool_available(call, document):
                        continue
                    if not any(m["id"] == call.arguments["model"] for m in binding["models"]):
                        raise ValueError("Refresh the models on the requested collaborator connection")
                    call.usage_label = binding.get("name", binding["provider"]) + USAGE_SEPARATOR + billing_label(binding["provider"])
                    call.approval = True
                    call.approval_started = time.monotonic()
                    if self.standing_consent(call, binding):
                        # The person's visible setting stands in for this click; the
                        # activity row and the receipt still show it and its usage.
                        call.automatic = True
                        call.usage_label += USAGE_SEPARATOR + STANDING_CONSENT   # English, as the model reads it.
                        self.emit("activity", {"id": call.id, "status": "running", "collaborator": call.usage_label})
                        budget.executions += 1
                        self.execute_tool(call, executor, document)
                        continue
                    self.emit("activity", {"id": call.id, "status": "approval", "collaborator": call.usage_label})
                except (RuntimeError, ValueError) as error:
                    if not self.expire_tool(call):
                        self.finish_tool(call, {"error_code": refusal_code(error), "error": str(error)})
            elif agent_catalog_ux.is_read_only_tool_call(call.name, call.arguments, READ_ONLY_TOOLS):
                budget.executions += 1
                self.execute_tool(call, executor, document)
            else:
                try:
                    mode = clean_options(self.state.get("options"))["approval"]
                    if mode == "READ_ONLY" or coach_controls.is_coaching(self):
                        self.finish_tool(call, {"error_code": 'READ_ONLY', "error": coach_controls.read_only_error(self, "This chat is read-only. Scene, library and paid usage changes are disabled; do not retry them.")})
                        continue
                    if merge_hold.deferred(self, call):   # A′: it binds after its chat's earlier merge (merge_hold).
                        continue
                    call.precondition = self._precondition(call, executor)
                    if not self._tool_available(call, document):
                        continue
                    review_again.label_usage(call, executor)   # The paid account and price its card shows.
                    call.approval = True
                    call.approval_started = time.monotonic()
                    if apply_mutation and not call.recovery_review and (self._automatic_script(call) or self._auto_bounded(call, mode)):
                        call.automatic, call.consent_kind = True, self.script_consent_kind(call) or ""
                        # UI supplies an UNDO operator bound to THIS controller,
                        # even when another conversation is currently displayed.
                        if self._approve_automatically(call, executor, document):
                            self._pump_native_jobs(executor, document, budget, commit_mutation)
                        else:
                            budget.executions += 1
                            apply_mutation(call)
                        continue
                    review_again.show_card(self, call, prepare_review)   # Its card says it waits.
                except Exception as error:
                    if not self.expire_tool(call) and self.pending.get(call.id) is call:
                        # Refused at dispatch, before approval: nothing of this call ran
                        # (an automatic approval's own failures finish it before here).
                        unchanged = not (call.executing or call.authorized or call.mutation_started)
                        self.finish_tool(call, error_result(error, **({"scene_changed": False} if unchanged else {})))

    def execute_tool(self, call, executor, document):
        executor, document = bound_target(self, executor, document)  # A worker Blender's chat: its own (worker_routing).
        started = time.monotonic()
        try:
            return self._execute_tool(call, executor, document)
        finally:
            self._main_thread_block(getattr(call, "metrics", None), started)

    def _execute_tool(self, call, executor, document):
        executor.studio_context = self
        if ((call.name == attachment_file.TOOL or
             call.name == "angelo_team_library_import" and call.arguments.get("into", "SCENE") == "SCENE")
                and self.pending.get(call.id) is call
                and call.document == document and getattr(call, "attachment_target", None) is None):
            from .one_file_target import ImportTarget
            call.attachment_target = ImportTarget(getattr(executor, "window", None), document)
        if edit_tool_hold.wait(self, call):
            return edit_tool_hold.EXECUTION_WAITING   # The person's tool runs: nothing ran, its click mark kept; the pump resumes it.
        clicked = review_again.take_click(call)   # The person's own Approve on its card (review_again), read once.
        if self.pending.get(call.id) is not call or call.executing or getattr(call, "folder_executor", None) is not None:
            return
        if not self._tool_available(call, document):
            return
        if self.supports_native_job(call, executor):
            self.approve_tool(call, executor, document)
            return
        if merge_hold.waits(self, call):   # Its chat's own bound edit has not run yet; the pump applies it once it has.
            return review_again.keep_click(call, clicked, merge_hold.WAITING)   # Its click answers its resume too.
        if not agent_catalog_ux.is_read_only_tool_call(call.name, call.arguments, READ_ONLY_TOOLS) and coach_controls.is_read_only(self):
            self.finish_tool(call, {"error_code": 'READ_ONLY', "error": coach_controls.read_only_error(self, "This chat is read-only; no change was applied")})
            return
        try:
            self.require_script_authorized(call)
            if review_again.unanswered(call, clicked):
                return   # Asked again since this approval was queued: only a click on the card as it is now runs it.
            self._approval_wait(call)
            if call.precondition is not None:
                current = self._precondition(call, executor)
                if not self._tool_available(call, document):
                    return
                if not stale_binding.same(current, call.precondition):   # A NaN equals a NaN in its place.
                    if review_again.renew(self, call, executor, current, change := self._binding_change(call, executor, current), clicked):
                        return   # The person's click found it changed: its card asks again (review_again).
                    raise stale_binding.refusal(call, executor, current, change)
            # Precondition reads may themselves take long enough for the call to
            # expire or for Stop to arrive. Recheck immediately before mutation.
            if not self._tool_available(call, document):
                return
            # A call refused from its arguments alone takes no checkpoint (attachment_file.refused_up_front).
            mutating = not agent_catalog_ux.is_read_only_tool_call(call.name, call.arguments, READ_ONLY_TOOLS) and self.requires_mutation_checkpoint(call.name) and not attachment_file.refused_up_front(self, call)
            if mutating:
                self.ensure_request_checkpoint()
                if not self._tool_available(call, document):
                    return
                if call.attachment_target is not None:
                    call.attachment_target.checkpoint = pending_delivery.request_checkpoint(self)
            self.require_script_authorized(call)
            call.approved = bool(call.approval)
            folder_read = call.name == attachment_file.TOOL and "path" in call.arguments
            # A folder read owns its target while queued and remains revocable until attachment_folder.finish.
            team_download = call.name == "angelo_team_library_import"
            if not (folder_read or team_download):
                self._journal_tool(call, "execution_started")
            if not self._tool_available(call, document):
                return
            self.require_script_authorized(call)
            if folder_read:
                from .one_file_target import DeferredImportDelivery
                marks = {"folder_executor": executor, "folder_delivery": DeferredImportDelivery(self, call)}
            else:
                marks = {"executing": True, "mutation_started": mutating and not team_download}
            if not started_call(self, call, **marks):
                return self.expire_tool(call) and None   # Its turn ended after its last check (tool_deadlines).
            self.emit("activity", {"id": call.id, "status": "running"})
            self._turn_mutated = self._turn_mutated or call.mutation_started
            if call.metrics:
                if self.is_native_action(call.name):
                    call.metrics.mark("first_native_action_ms")
                call.metrics.count("tool_executions")
            if call.name == "angelo_delegate":
                if not call.approval or not self.delegation_resolver:
                    raise RuntimeError("No connected collaborator is available")
                if self._delegations_this_turn >= 2:
                    raise RuntimeError("The limit is two read-only consultations per user request")
                binding = self.delegation_resolver(call.arguments["connection_id"])
                if not any(m["id"] == call.arguments["model"] for m in binding["models"]):
                    raise ValueError("This model is not advertised by the selected collaborator connection")
                observation = self._measure(call.metrics, "execution_ms", lambda: executor.execute("angelo_inspect_scene", {}))
                if not self._tool_available(call, document):
                    return
                if isinstance(observation.get("objects"), list):
                    observation["objects"] = observation["objects"][:64]
                from .delegation import NativeDelegate
                job = NativeDelegate(self, call, binding, observation)
                self.delegate_jobs[call.id] = job
                self._delegations_this_turn += 1
                call.approval = False
                job.start()
                return
            elif call.name == context_folder_host.TOOL:   # The attached folder, read on its own thread.
                return context_folder_host.start(self, call)
            elif call.name == context_folder_write.TOOL:   # A text file in the working folder (its own checks).
                result = self._measure(call.metrics, "execution_ms", lambda: context_folder_write.run(self, call))
            elif call.name == attachment_file.TOOL and "path" in call.arguments:   # A folder's file: on its own thread.
                return attachment_file.run(self, call)
            elif call.name == attachment_file.TOOL:   # This chat's attachment, brought into the scene.
                result = self._measure(call.metrics, "execution_ms", lambda: attachment_file.run(self, call))
            elif call.name in FILE_TOOLS:
                if call.name in {"angelo_write_file", "angelo_delete_file"}: project_folder.require_available_workspace(self, as_refusal=True)
                result = self._measure(call.metrics, "execution_ms", lambda: file_tool_text.execute(   # Outside: said.
                    self.files, call.name, call.arguments, self.checkpoints, self.request_checkpoint))
            elif call.name == script_store.TOOL_NAME:  # This conversation's own transcript, not the scene.
                result = script_store.read(self, call.arguments)
            elif call.name == "angelo_scene_program" and agent_catalog_ux.is_pure_catalog_program(call.arguments):
                result = agent_catalog_ux.run_pure_catalog_program(call.arguments)
            elif call.name == "angelo_read_reference":
                records = self.turn_attachments + [r for m in self.state["messages"] for r in m.get("references", [])]
                reference = next((r for r in records if Path(r["path"]).stem == call.arguments["reference"]), None)
                if reference is None:
                    raise ValueError("This reference wasn't attached to this conversation")
                # Main thread: never reads a PDF. A PDF the worker did not prime is extracted in the background.
                result = self._measure(call.metrics, "execution_ms", lambda: self.references.read(
                    reference, call.arguments["start"], call.arguments["length"], block=False))
            else:
                if call.name in {'angelo_sculpt_view', 'angelo_sculpt_target', 'angelo_sculpt_review', 'angelo_view'} | RIG_IMAGE_TOOLS:
                    executor.observation_store = self.references
                # A flow run reads its approved card choices from the executing call.
                self.executing_call, shown = call, document_scene.shown_scene(executor)
                try:
                    if agent_catalog_ux.is_read_only_tool_call(call.name, call.arguments, READ_ONLY_TOOLS):
                        with collect_recovery_evidence() as records:
                            result = self._measure(call.metrics, "execution_ms", lambda: executor.execute(call.name, call.arguments))
                        if isinstance(result, dict) and not result.get("error"):  # A failed one: recovery_barrier.refused.
                            if getattr(self, "_external_direct", False):
                                result, self._pending_direct_read_credit = self.recovery_barrier.defer_read(call.name, records, result)
                            else:
                                result = self.recovery_barrier.read(call.name, records, result, credit=call.parent_call is None)
                    else:
                        result = self._measure(call.metrics, "execution_ms", lambda: executor.execute(call.name, call.arguments))
                finally:
                    self.executing_call = None
                    moved = document_scene.keep_shown(self, executor, shown)   # Its own call moved the window: back.
                if moved and isinstance(result, dict):
                    result["window_scene"] = moved   # The model is told the window went back (break-it R3-M-2).
                if isinstance(result, StudioPending):
                    self.media_jobs[call.id] = result
                    call.approval = False
                    if getattr(result, "timeout", None):
                        call.expires = time.monotonic() + result.timeout
                    call.shown_status = self.status = getattr(result, "status_text", "") or ("Generating media" if call.name.endswith("generate")
                        or call.name in FLOW_USAGE else "Enhancing prompt")
                    running = {"asset_id": result.asset_id, "account": call.usage_label,
                               "note": getattr(result, "activity_note", "") or "Provider work runs in the background. Stopping this turn starts nothing new; submitted work may still finish and be billed, and a video keeps running into the library."}
                    if getattr(result, "run_id", None):
                        running["run_id"] = result.run_id
                    self.emit("activity", {"id": call.id, "status": "running", "result": running})
                    return
        except script_errors.SCRIPT_FAILURES as error:  # A tool's SystemExit or KeyboardInterrupt never ends Angelo.
            if not call.executing and self.expire_tool(call):
                return
            if not isinstance(error, Exception):  # Named: never a bare exit status, nor an empty error.
                error = RuntimeError(type(error).__name__ + (": " + str(error) if str(error) else ""))
            result = error_result(error, **({} if call.executing else stale_binding.NOT_STARTED))  # Only started_call sets executing here.
            if call.mutation_started and getattr(error, 'partial_changes_possible', True):
                # The executor could have failed after changing data. Unless it explicitly identifies a
                # preflight failure, never hide that uncertainty behind a bare error or blindly retry/auto-Undo.
                result.update(partial_changes_possible=True,
                    recovery="Inspect the scene and restore the pre-request snapshot if needed. Check Undo history before undoing. Do not automatically retry; external effects may not be undoable.")
                if call.name not in FILE_TOOLS and (call.name not in STUDIO_NAMES or call.name == "angelo_studio_import_3d") and call.name != "angelo_set_workspace_mode":
                    result['changes'] = {"added": [], "removed": [],
                        "modified": [{"name": call.arguments.get('object', 'Scene'), "fields": ['unverified changes']}],
                        "truncated": True, "uncertain": True, "scope": "Execution failed before final read-back; changes are unverified"}
        result = self.script_result(call, result)
        return self.finish_tool(call, result)

    def decline_tool(self, key):
        if key in self.pending and not self.expire_tool(call := self.pending[key]):
            self.finish_tool(call, {"error_code": 'DECLINED', "error": "The user declined this operation. Do not repeat it."})

    _observe_tool_result = staticmethod(pending_delivery.observe_tool_result)

    def finish_tool(self, call, result, *, persist=True):
        if self.pending.get(call.id) is not call or self._defer_preparation_finish(call, result, persist):
            return
        if call.name == pending_delivery.TEAM_IMPORT:
            if (result := pending_delivery.finish_team_import(self, call, result)) is None: return
        elif getattr(call, "folder_executor", None) is not None:
            if (result := pending_delivery.finish_folder_import(self, call, result)) is None: return
        if isinstance(result, dict) and result.get("partial_changes_possible"):
            result = dict(result)
            if call.name in {attachment_file.TOOL, pending_delivery.TEAM_IMPORT}:
                from .one_file_feedback import recovery_message
                receipt = result.get("native_import") or {}
                result["request_checkpoint"] = receipt.get("request_checkpoint")
                result["recovery"] = recovery_message(result)
            else:
                result.setdefault("request_checkpoint", self.request_checkpoint)
        preparation = call.finished_preparation
        if preparation is not None:
            if preparation.delivering:
                return
            preparation.delivering = True
        result = edit_tool_hold.noted(call, self._preparation_result(call, result))
        clear_review(call)
        if call.name == "angelo_delegate":
            job = self.delegate_jobs.pop(call.id, None)
            if job:
                job.cancel()
            for child in list(self.pending.values()):
                if child.parent_call is call and not self._end_closed_delivery(child) and not child.executing:
                    self.finish_tool(child, {"error_code": "CANCELLED", "error": "The parent consultation ended"}, persist=persist)
        self._approval_wait(call)
        captured = (getattr(self, "remote_captures", {}).pop(call.id, None)  # A worker's (remote_executor), else ours.
                    or program_completion.capture_program(self.native_jobs.get(call.id)))
        program = call.program_arguments or getattr(self.native_jobs.get(call.id), "program", None)  # Its writes.
        if threading.current_thread() is not threading.main_thread() and (deferred := deferred_stage_cleanup.defer_native_finish(self, call, result, program=program, persist=persist)) is not deferred_stage_cleanup.NOT_DEFERRED:
            return deferred
        cleanup = stage_recheck.merge_cleanup(getattr(call, "staging_cleanup", None), self._discard_native_job(call))
        call.staging_cleanup = None
        if cleanup and cleanup.get("staging_cleanup_pending") and getattr(call, "_deferred_retry_job", None) is not None:
            return deferred_stage_cleanup.defer_retry_finish(self, call, result, cleanup, program=program, persist=persist)
        if cleanup and isinstance(result, dict):
            result = stage_recheck.apply_cleanup(result, cleanup, self.request_checkpoint)
        try:
            result = json.loads(self.redact(json.dumps(result, ensure_ascii=False, allow_nan=False)))
            if not isinstance(result, dict):
                raise ValueError("Tool results must be objects")
        except (ValueError, TypeError, RecursionError, OverflowError):
            result = serialization_failure(self, call, result)
            result = json.loads(self.redact(json.dumps(result, ensure_ascii=False, allow_nan=False)))
        result = review_again.finished(call, dict(result, native_dispatch_wait_ms=call.dispatch_wait_ms))
        if problems := chat_changes.report_problems(result.get("changes"), result.get("file_changes")):   # One schema.
            result = chat_changes.drifted(call.name, problems, result)
        if result.get("error"):
            result.setdefault("error_code", "UNKNOWN")
            if call.activity_published:
                if getattr(self, "_external_direct", False) and call.name in READ_ONLY_TOOLS:
                    result, self._pending_direct_read_credit = self.recovery_barrier.defer_read(call.name, {}, result)
                else:
                    result = self.recovery_barrier.refused(call.name, call.arguments, result, credit=call.parent_call is None, program=program)
        with self.lock:
            if self.pending.get(call.id) is not call:
                return
            self.pending.pop(call.id)
            result = complete_result(self, call, result, persist=persist)
        self._observe_tool_result(call.result_observer, result)
        call_status.settle(self, call)   # The live row stops naming its work.
        completion = program_completion.mint_completion(self, call, captured, result)
        if call.metrics:
            call.metrics.count("tool_completions")
            if result.get("error") or result.get("success") is False:
                call.metrics.count("tool_failures")
                # A content-free class (failure_codes), never the error text.
                call.metrics.count("failure_" + failure_code(result))
            if (call.executing and call.mutation_started and self.is_native_action(call.name)
                    and call.name not in READ_ONLY_TOOLS):
                changed, verified = scene_outcome_evidence(result)
                if changed:
                    call.metrics.mark("first_scene_change_ms")
                if verified:
                    call.metrics.mark("first_verified_result_ms")
        if call.activity_published:
            arguments = coach_controls.activity_arguments(self, call, program)
            self.emit("activity", {"id": call.id, "tool": call.name, "arguments": arguments,
                                   "status": "failed" if result.get("error") or result.get("success") is False else "completed", "result": result, **call_ended.event(call, result)})
        program_completion.deliver_completion(self, call, result, completion)
        if call.local:
            self._finish_metrics("failed" if result.get("error") else "completed")
            try:
                if persist and not self._closing and threading.current_thread() is threading.main_thread():
                    self.pump_events()
            finally:
                self.busy, self.status = False, "Failed" if result.get("error") else "Completed"
        self.version += 1
        return result

    def cancel_tools(self, reason, *, persist=True):
        pending_delivery.sweep_folder_admissions(self, attachment_folder.problem("CANCELLED", reason))
        while self._observation_requests:
            _fence, callback = self._observation_requests.pop(0)
            guard_work.run(callback, {"error_code": 'CANCELLED', "error": reason})
        for call in list(self.pending.values()):
            if pending_delivery.deferred_import(call):
                pending_delivery.cancel_import(self, call, reason, persist=persist)
                continue
            if call.native_preparation is not None and not call.mutation_started:
                self.finish_tool(call, {"error_code": "CANCELLED", "error": reason, "cancelled": True}, persist=persist)
                continue
            if call.committing or call.executing and call.mutation_started:
                # A running native commit is atomic. Report its real read-back
                # when it returns; never discard or auto-Undo already-live work.
                continue
            if call.staging:
                self.finish_tool(call, {"error_code": 'CANCELLED', "error": reason, "cancelled": True, "scene_changed": False,
                                        "partial_changes_possible": False,
                                        "note": "Uncommitted staged edits were discarded; committed user history was not undone."}, persist=persist)
            elif call.id in self.media_jobs:
                job = self.media_jobs.pop(call.id)
                job.cancel()
                self.finish_tool(call, getattr(job, "stopped_result", None) or {"error_code": "CANCELLED", "error": "Studio monitoring stopped. Submitted work may still finish and be billed; no automatic retry.", "asset_id": job.asset_id}, persist=persist)
            elif call.id in self.delegate_jobs:
                self.delegate_jobs.pop(call.id).cancel(reason)
                self.finish_tool(call, {"error_code": 'CANCELLED', "error": reason, "read_only": True}, persist=persist)
            elif not call.executing:
                self.finish_tool(call, {"error_code": 'CANCELLED', "error": reason}, persist=persist)

    def stop(self, reason=None):  # ``reason``: an automatic end's, for the calls it cancels (worker_routing.end_turn).
        with self.lock:
            fence = RequestFence.capture(self)
            self.cancelled = True
        self.stops = getattr(self, "stops", 0) + 1
        self.cancel_tools(reason or "The user cancelled this turn; no operation was applied")
        if self.provider:
            stop_request = getattr(self.provider, "stop_request", None)
            target = (lambda: stop_request(fence)) if callable(stop_request) else self.provider.stop
            threading.Thread(target=target, daemon=True).start()
        if self.voice:
            threading.Thread(target=self.voice.stop, daemon=True).start()
        self.status = "Stopping" if self.busy else "Interrupted"
        self.version += 1

    def close(self):
        self.recovery_barrier.clear()
        self._initial_recovery_evidence = {}
        self.inbox.turn_ended(False, "relaunch")   # Its pending messages stay with the chat, paused.
        chat_pending.save(self, final=True)
        self.cancel_tools("Blender chat disconnected")
        self.invalidate_native_stages("Blender chat disconnected; retained previews were discarded")
        deferred_stage_cleanup.settle_on_close(self)
        chat_changes.dispose(self)
        self._closing = True
        self._finish_metrics("interrupted")
        if self.voice:
            self.voice.stop()
        runtime_prewarm.forget(self)  # Its provider is closed below, or was by whoever replaced it.
        if self.provider:
            self.provider.close()
        save_observed_state(self, compact=True)  # One base line again, readable by every build; never stops a close.
        write_turn.close_folder(self.telemetry)  # Its owed receipts and usage; nothing writes into it after this.


from . import controller_entries  # noqa: E402,F401  The entries behind its grants (grant_guard.entry).
