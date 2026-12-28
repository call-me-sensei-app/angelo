# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Direct typed-tool client over one ``Angelo --background`` worker process (2.4.0).
Shared by parallel external-subagent parts and zero-GUI background file sessions; no ``bpy``.
"""

import os
import threading
import time
import uuid
from pathlib import Path

from . import external_direct, identifiers, perf_flags, program_camera, tool_specs, worker_process, worker_refusals, worker_values
from .claude_direct_schema import typed_arguments
from .external_requests import _digest
from .worker_script import SCRIPT

READ_SECONDS = 60.0
EDIT_SECONDS = 240.0
NO_SCRIPTS_IN_WORKER = (
    "angelo_execute_python requires exact-code human review in Angelo's window and is unavailable in "
    "unattended background or parallel part workers. A background worker runs only typed scene, program "
    "and recipe tools; angelo_execute_python runs in the open Angelo window."
)


def _decoded_b64_size(text):
    length = len(text)
    padding = 2 if text.endswith("==") else 1 if text.endswith("=") else 0
    return max(0, (length * 3) // 4 - padding)


def _extract_worker_images(value, out, budget=None):
    """Strip ``image_b64`` / ``png_b64`` and private ``path`` fields from worker views into MCP image entries."""
    if budget is None:
        budget = [0]
    if isinstance(value, dict):
        raw_b64 = value.get("image_b64") if isinstance(value.get("image_b64"), str) else value.get("png_b64")
        if isinstance(raw_b64, str):
            size = _decoded_b64_size(raw_b64)
            if budget[0] + size <= external_direct.MAX_TOTAL_IMAGE_BYTES:
                budget[0] += size
                mime = value.get("mime_type") if isinstance(value.get("mime_type"), str) else "image/png"
                entry = {"mimeType": mime, "data": raw_b64}
                if isinstance(value.get("id"), str): entry["id"] = value["id"]
                if isinstance(lbl := (value.get("label") or value.get("view") or value.get("name")), str) and lbl: entry["label"] = lbl
                out.append(entry)
            return {k: v for k, v in value.items() if k not in ("image_b64", "mime_type", "png_b64", "path", "file_path", "image_path")}
        return {k: _extract_worker_images(v, out, budget) for k, v in value.items() if k not in ("path", "file_path", "image_path")}
    return [_extract_worker_images(item, out, budget) for item in value] if isinstance(value, list) else value


def _read_timeout_for(tool, validated):
    """Give background ``angelo_view`` (RENDERED/LIT/MATERIAL) host timeout above render & EEVEE shader-compile budgets."""
    if tool == "angelo_view" and isinstance(validated, dict):
        sh = str(validated.get("shading") or "").upper()
        if sh == "RENDERED":
            from . import view_render_timing
            return max(READ_SECONDS, float(view_render_timing.look_timeout(2.0, 45.0, cycles=True)))
        if sh in ("LIT", "MATERIAL"):
            return max(READ_SECONDS, 180.0)
    return READ_SECONDS


def _decode_worker_error(answer):
    if not isinstance(answer, dict):
        return {"error": "Worker returned an unexpected response", "error_code": "UNSUPPORTED", "scene_changed": False}
    raw = answer.get("error")
    if not raw:
        return None
    try:
        from .headless_worker_helpers import sanitize_worker_refusal
        decoded = worker_values.decode_error(raw)
        code = getattr(decoded, "code", None) or "UNSUPPORTED"
        result = {"error": sanitize_worker_refusal(decoded), "error_code": str(code), "scene_changed": False}
        if getattr(decoded, "partial_changes_possible", None) is True:
            result["partial_changes_possible"] = True
        details = getattr(decoded, "details", None)
        if isinstance(details, dict):
            result["refusal_details"] = details
        return result
    except Exception:  # noqa: BLE001
        from .headless_worker_helpers import sanitize_worker_refusal
        text = raw.get("message") if isinstance(raw, dict) else str(raw)
        return {"error": sanitize_worker_refusal(text or "Worker call failed"), "error_code": "UNSUPPORTED", "scene_changed": False}


class WorkerDirectClient:
    """Thread-safe direct-tool wrapper around one ``worker_process.WorkerProcess``."""

    def __init__(self, file_path, *, environ=None, worker_factory=None):
        self.path = Path(file_path)
        env = dict(os.environ if environ is None else environ)
        env["ANGELO_WORKER_CHAT_HOST"] = "0"   # Shadow-request mode: no in-worker LLM chat host.
        factory = worker_factory or worker_process.WorkerProcess
        self.worker = factory(self.path, environ=env)
        self.session_id = str(uuid.uuid4())
        self.table = identifiers.IdentifierTable("worker")
        self.session_aliases = {}
        self.lock = threading.Lock()
        self._state_lock = threading.Lock()
        self.layout = None
        self.revision = 0
        self.file_identity = None
        self.file_identity_unknown = False
        self.last_call_saved = False
        self.busy = False
        self.gpu_verdict = None
        self.closed = False
        self._sent_identifiers = None
        self._confirmed_credits = []
        self.on_credits_evicted = None
        reads, edits = worker_refusals.worker_tools()
        self.reads = frozenset(reads)
        self.edits = frozenset(edits - {SCRIPT})
        self.allowed = self.reads | self.edits

    def _is_closed(self):
        with self._state_lock:
            return self.closed

    def start(self):
        with self.lock:
            if self._is_closed():
                raise worker_process.WorkerUnavailable("Worker was closed before starting", sent=False)
            self.worker.start()
            if self._is_closed():
                try:
                    self.worker.stop()
                except Exception:  # noqa: BLE001
                    pass
                raise worker_process.WorkerUnavailable("Worker was closed while starting", sent=False)
            ready = getattr(self.worker, "ready", None)
            if isinstance(ready, dict) and isinstance(ready.get("layout"), dict):
                self.layout = ready["layout"]
                self.revision = int(self.layout.get("revision") or 0)
        return self.layout

    def alive(self):
        return not self._is_closed() and bool(getattr(self.worker, "alive", lambda: False)())

    def _identifier_fields(self):
        table_dict = self.table.to_dict("worker")
        table_digest = _digest(table_dict)
        if table_digest == self._sent_identifiers:
            return {"identifiers_digest": table_digest}
        self._sent_identifiers = table_digest
        return {"identifiers": table_dict, "identifiers_digest": table_digest}

    def _request_bound(self, op, timeout, **fields):
        for _attempt in range(2):
            answer = self.worker.request(op, timeout, session=self.session_id,
                                         **fields, **self._identifier_fields())
            if not isinstance(answer, dict) or not answer.get("resend_identifiers"):
                return answer
            self._sent_identifiers = None
        return {"error": {"type": "RefusalError", "code": "OWNERSHIP",
                          "message": "The worker could not take this session's observed handles; nothing ran"}}

    def vet_source(self, *, check_relative=False, source_dir=None, state_directory=None,
                   reject_linked_libraries=False, private_roots=None, private_families=None):
        """Ask the isolated worker (loaded with ``--disable-autoexec``) to check for scripted drivers,
        auto-running text scripts, private/symlinked linked libraries and external assets, and
        (optionally) unpacked relative ``//`` assets — returning a bounded summary."""
        with self.lock:
            if self._is_closed() or not self.alive():
                raise worker_process.WorkerUnavailable("This background worker has closed", sent=False)
            payload = {"check_relative": bool(check_relative)}
            if source_dir is not None:
                payload["source_dir"] = os.fspath(source_dir)
            if state_directory is not None:
                payload["state_directory"] = os.fspath(state_directory)
            if reject_linked_libraries:
                payload["reject_linked_libraries"] = True
            if private_roots:
                payload["private_roots"] = [os.fspath(r) for r in private_roots]
            if private_families:
                payload["private_families"] = [[os.fspath(p), str(pref)] for p, pref in private_families]
            answer = self.worker.request("vet_source", READ_SECONDS, **payload)
            err = _decode_worker_error(answer)
            if err is not None:
                raise RuntimeError(err["error"])
            return answer

    def confirm_read_delivery(self, token):
        """Record that a read carrying ``token`` was delivered over the caller-facing transport."""
        if not isinstance(token, str) or not token:
            return
        with self._state_lock:
            if not self.closed:
                self._confirmed_credits.append(token)
                if len(self._confirmed_credits) > 1024:
                    del self._confirmed_credits[:-1024]

    def _flush_confirmed_credits(self):
        """Flush caller-delivered read credits to the worker before running the next call (caller holds ``self.lock``)."""
        with self._state_lock:
            if not self._confirmed_credits or self.closed:
                return
            tokens, self._confirmed_credits = list(self._confirmed_credits), []
        try:
            self.worker.request("credit_read", READ_SECONDS, tokens=tokens)
        except Exception:  # noqa: BLE001 - worker may be a minimal mock or closed; never mask real call.
            pass

    def call(self, tool, arguments, *, deliver_out=None, defer_save=False, prefer_png=False):
        """Run one typed windowless tool in this worker; returns ``(code, message, result_dict)``.

        When ``deliver_out`` (a list) is provided and the worker returned a deferred recovery credit token,
        appends a zero-arg delivery callback to ``deliver_out`` so the caller-facing transport credits the
        read ONLY after delivering the response. Otherwise confirms delivery synchronously before returning.
        """
        if self._is_closed():
            return "unavailable", "This background worker has closed", {"tool": tool}
        if tool == SCRIPT:
            return "refused", NO_SCRIPTS_IN_WORKER, {"tool": tool, "error": NO_SCRIPTS_IN_WORKER, "scene_changed": False}
        if tool not in self.allowed:
            refused = worker_refusals.in_worker(tool, arguments)
            message = str(refused) if refused is not None else f"{tool} does not run in a background worker"
            return "refused", message, {"tool": tool, "error": message, "scene_changed": False}
        if tool == "angelo_scene_program" and isinstance(arguments, dict) and "programs" in arguments:
            from . import headless_session_batch
            return headless_session_batch.run_program_batch(self, arguments, deliver_out=deliver_out)
        refused = worker_refusals.in_worker(tool, arguments)
        if refused is not None:
            return "refused", str(refused), {"tool": tool, "error": str(refused), "scene_changed": False}

        with self.lock:
            if self._is_closed():
                return "unavailable", "This background worker has closed", {"tool": tool}
            try:
                from . import headless_session_batch
                _t_val = time.perf_counter()
                validated = headless_session_batch.validate_direct_with_aliases(self, tool, arguments)
                perf_flags.record_since("validate", _t_val, tool=tool)
            except headless_session_batch.AliasCollisionError as error:
                return "invalid", str(error), {"tool": tool, "error": str(error), "error_code": "ALIAS_COLLISION", "scene_changed": False}
            except ValueError as error:
                from .headless_worker_helpers import sanitize_worker_refusal
                emsg = sanitize_worker_refusal(error)
                details = {"tool": tool, "error": emsg}
                if not ((tool == "angelo_scene_program" and emsg.startswith("operations["))
                        or any(k in emsg for k in ("allowed:", "is not an object handle", "has no revision"))):
                    if (schema := external_direct.exact_schema_for(tool, arguments=arguments, error_message=emsg)) is not None:
                        details["exact_schema"] = schema
                try:
                    from .agent_catalog_ux import build_recovery_hint
                    if (hint := build_recovery_hint(tool, arguments, emsg)): details["recovery_hint"] = hint
                except Exception: pass  # noqa: BLE001
                return "invalid", emsg, details

            self._flush_confirmed_credits()
            self.busy = True
            _t_exec = time.perf_counter()
            try:
                if tool in self.reads:
                    answer = self.worker.request("execute", _read_timeout_for(tool, validated), session=self.session_id,
                                                 name=tool, arguments=validated, gpu_verdict=self.gpu_verdict,
                                                 direct=True, **({"prefer_png": True} if prefer_png else {}))
                    perf_flags.record_since("query_digest" if tool == "angelo_query" else "worker_exec", _t_exec, tool=tool)
                    verdict = answer.get("gpu_verdict") if isinstance(answer, dict) else None
                    if isinstance(verdict, list) and len(verdict) == 2 and type(verdict[0]) is bool:
                        self.gpu_verdict = verdict
                    if tool == "angelo_view":
                        from .headless_worker_helpers import refresh_scene_revision
                        refresh_scene_revision(self.table, answer)
                else:
                    self.last_call_saved = False
                    prev_revision = self.revision
                    program_args = validated
                    if tool == "angelo_scene_program" and program_camera.needs_camera(validated):
                        hosted = self.worker.request("host_program", READ_SECONDS, session=self.session_id,
                                                     arguments=validated)
                        err = _decode_worker_error(hosted)
                        if err is not None:
                            return external_direct.format_result(tool, err, table=self.table)
                        if isinstance(hosted.get("value"), dict):
                            program_args = hosted["value"]
                    pre = self._request_bound("precondition", READ_SECONDS, name=tool, arguments=program_args)
                    err = _decode_worker_error(pre)
                    for _ in range(2):
                        if err is None or not headless_session_batch.retry_precondition_if_hydrated(self, tool, err, explicit_args=arguments, program_args=program_args):
                            break
                        pre = self._request_bound("precondition", READ_SECONDS, name=tool, arguments=program_args)
                        err = _decode_worker_error(pre)
                    if err is not None:
                        return external_direct.format_result(tool, err, table=self.table)
                    exec_fields = {"name": tool, "arguments": program_args, "approved": pre.get("value"),
                                   "direct": True, "gpu_verdict": self.gpu_verdict}
                    if defer_save:
                        exec_fields["defer_save"] = True
                    answer = self._request_bound("execute", EDIT_SECONDS, **exec_fields)
                    perf_flags.record_since("worker_exec", _t_exec, tool=tool)
                    if isinstance(answer, dict):
                        if isinstance(v := answer.get("gpu_verdict"), list) and len(v) == 2 and type(v[0]) is bool: self.gpu_verdict = v
                        if isinstance(answer.get("layout"), dict): self.layout = answer["layout"]
                        if isinstance(answer.get("revision"), int): self.revision = answer["revision"]
                        if answer.get("saved"):
                            self.last_call_saved = True
                            sid = answer.get("saved_identity")
                            self.file_identity, self.file_identity_unknown = ((sid[0], sid[1]), False) if isinstance(sid, list) and len(sid) == 2 else (None, True)
                        elif "saved" not in answer and self.revision > prev_revision:
                            self.last_call_saved = True
            except worker_process.RequestRefused as error:
                return "invalid", str(error), {"tool": tool, "error": str(error), "scene_changed": False}
            except worker_process.WorkerUnavailable as error:
                if getattr(error, "timed_out", False):
                    self.stop(save_dirty=False, preempt=True)
                return "unavailable", str(error), {"tool": tool, "error": str(error),
                                                   "timed_out": bool(getattr(error, "timed_out", False))}
            finally:
                self.busy = False

            # If stop() closed this worker while the request was running, never report a late success.
            if self._is_closed():
                return "unavailable", "This background worker was stopped before the call finished", {"tool": tool}

            err = _decode_worker_error(answer)
            if err is not None:
                return external_direct.format_result(tool, err, table=self.table)
            evicted = answer.get("evicted_credit_tokens") if isinstance(answer, dict) else None
            if evicted and callable(self.on_credits_evicted):
                try:
                    self.on_credits_evicted(evicted)
                except Exception:  # noqa: BLE001
                    pass
            credit_token = answer.get("recovery_credit_token") if isinstance(answer, dict) else None
            if isinstance(credit_token, str) and credit_token:
                if deliver_out is not None:
                    hook = lambda t=credit_token: self.confirm_read_delivery(t)
                    hook.credit_token = credit_token
                    deliver_out.append(hook)
                else:
                    self.confirm_read_delivery(credit_token)
            raw_result = answer.get("result")
            images = []
            cleaned = _extract_worker_images(raw_result, images) if isinstance(raw_result, (dict, list)) else raw_result
            code, message, shown = external_direct.format_result(tool, cleaned, table=self.table)
            if code == "ok" and tool == "angelo_scene_program":
                from . import headless_session_batch
                headless_session_batch.record_created_aliases(self.session_aliases, self.table, shown, operations=validated.get("operations"))
            if images and isinstance(shown, dict):
                shown["images"] = images
            return code, message, shown

    def save(self, *, if_dirty=False):
        """Save the worker's file if dirty (or unconditionally). Raises ``RuntimeError`` on save errors."""
        with self.lock:
            if self._is_closed() or not self.alive():
                raise worker_process.WorkerUnavailable("This background worker has closed", sent=False)
            answer = self.worker.request("save", READ_SECONDS, if_dirty=if_dirty)
            err = _decode_worker_error(answer)
            if err is not None:
                raise RuntimeError(err["error"])
            if isinstance(answer.get("layout"), dict): self.layout = answer["layout"]
            if isinstance(answer.get("revision"), int): self.revision = answer["revision"]
            if answer.get("value"):
                saved_id = answer.get("saved_identity")
                ok_id = isinstance(saved_id, list) and len(saved_id) == 2
                self.file_identity, self.file_identity_unknown = ((saved_id[0], saved_id[1]), False) if ok_id else (None, True)
            return answer.get("value")

    def refresh_layout(self):
        with self.lock:
            if self._is_closed() or not self.alive():
                return self.layout
            answer = self.worker.request("layout", READ_SECONDS)
            if isinstance(answer, dict) and isinstance(answer.get("layout"), dict):
                self.layout = answer["layout"]
            return self.layout

    def export_preview(self, *, force=False, include_look=True):
        """Export a Three.js live preview snapshot from this background worker."""
        with self.lock:
            if self._is_closed() or not self.alive():
                return None
            answer = self.worker.request("preview_export", READ_SECONDS, force=bool(force),
                                         include_look=bool(include_look))
            if isinstance(answer, dict) and isinstance(answer.get("preview"), dict):
                return answer["preview"]
            return None

    def export_file(self, out_path, *, target=None, export_format="AUTO", selection_only=False, overwrite=False):
        """Export the worker's scene to a confined path on disk (with optional engine preset & preflight)."""
        with self.lock:
            if self._is_closed() or not self.alive():
                raise worker_process.WorkerUnavailable("This background worker has closed", sent=False)
            _t_exp = time.perf_counter()
            answer = self.worker.request(
                "export_file", EDIT_SECONDS, output_path=os.fspath(out_path), target=target,
                export_format=str(export_format or "AUTO"), selection_only=bool(selection_only), overwrite=bool(overwrite))
            if (err := _decode_worker_error(answer)) is not None: raise RuntimeError(err["error"])
            exported = answer.get("export") if isinstance(answer, dict) else None
            if not isinstance(exported, dict): raise RuntimeError("Background worker did not return an export report")
            perf_flags.record_since("glb_export", _t_exp, tool="angelo_export_file")
            return exported

    def import_file(self, source_path, *, asset_format=None, scale=1.0, max_objects=64, max_vertices=250_000):
        """Import a confined FBX/GLB/glTF/OBJ/STL asset into the worker's scene and auto-save."""
        with self.lock:
            if self._is_closed() or not self.alive():
                raise worker_process.WorkerUnavailable("This background worker has closed", sent=False)
            answer = self.worker.request(
                "import_file", EDIT_SECONDS, source_path=os.fspath(source_path), asset_format=asset_format,
                scale=float(scale), max_objects=int(max_objects), max_vertices=int(max_vertices))
            err = _decode_worker_error(answer)
            if err is not None: raise RuntimeError(err["error"])
            imported = answer.get("import") if isinstance(answer, dict) else None
            if not isinstance(imported, dict): raise RuntimeError("Background worker did not return an import report")
            if isinstance(imported.get("layout"), dict): self.layout = imported["layout"]
            if isinstance(imported.get("revision"), int): self.revision = imported["revision"]
            if imported.get("saved"):
                sid = imported.get("saved_identity")
                self.file_identity, self.file_identity_unknown = ((sid[0], sid[1]), False) if isinstance(sid, list) and len(sid) == 2 else (None, True)
            out = {k: v for k, v in imported.items() if k not in ("saved_identity", "layout")}
            if isinstance(out.get("imported_objects"), list):
                out = self.table.compact(out)
                self.table.observe({"objects": imported["imported_objects"]}, latest=False)
            if (scn_h := getattr(self.table, "scene_handle", None)):
                with self.table._lock: self.table._observed.pop(scn_h, None)
            return out

    def render_still(self, relative_output, *, resolution=None, samples=None, fmt="PNG", frame_start=None,
                     budget_seconds=300.0, timeout=330.0, overwrite=False, attach_thumbnail=False):
        """Render a bounded still image synchronously in the background worker."""
        with self.lock:
            if self._is_closed() or not self.alive():
                raise worker_process.WorkerUnavailable("This background worker has closed", sent=False)
            _t_rnd = time.perf_counter()
            answer = self.worker.request(
                "render_still", float(timeout), relative_output=str(relative_output),
                resolution=list(resolution) if resolution is not None else None,
                samples=int(samples) if samples is not None else None, format=str(fmt or "PNG").upper(),
                frame_start=int(frame_start) if frame_start is not None else None,
                budget_seconds=float(budget_seconds), overwrite=bool(overwrite),
                attach_thumbnail=bool(attach_thumbnail), gpu_verdict=self.gpu_verdict)
            err = _decode_worker_error(answer)
            if err is not None:
                v = (err.get("refusal_details") or {}).get("gpu_verdict") if isinstance(err.get("refusal_details"), dict) else None
                if isinstance(v, list) and len(v) == 2 and type(v[0]) is bool: self.gpu_verdict = v
                exc = RuntimeError(err["error"])
                if err.get("error_code"): exc.code = err["error_code"]
                raise exc
            if isinstance(answer, dict) and isinstance(v := answer.get("gpu_verdict"), list) and len(v) == 2 and type(v[0]) is bool:
                self.gpu_verdict = v
            rendered = answer.get("render") if isinstance(answer, dict) else None
            if not isinstance(rendered, dict): raise RuntimeError("Background worker did not return a render report")
            perf_flags.record_since("cycles_batch_shot", _t_rnd, tool="render_still")
            from .headless_worker_helpers import refresh_scene_revision
            refresh_scene_revision(self.table, answer, pop_if_missing=True)
            return rendered

    def render_stills_batch(self, shots, *, budget_seconds=300.0, timeout=360.0, overwrite=False, attach_thumbnail=False):
        """Render 1-8 camera shots in a single persistent GPU session in the background worker."""
        with self.lock:
            if self._is_closed() or not self.alive():
                raise worker_process.WorkerUnavailable("This background worker has closed", sent=False)
            exp = []
            for s in shots:
                d = dict(s)
                if isinstance(d.get("camera"), str) and identifiers.SHORT_HANDLE.fullmatch(d["camera"]):
                    if (lh := self.table.known_handle(d["camera"])): d["camera"] = lh
                exp.append(d)
            ans = self.worker.request("render_stills_batch", float(timeout), shots=exp, budget_seconds=float(budget_seconds),
                                      overwrite=bool(overwrite), attach_thumbnail=bool(attach_thumbnail), gpu_verdict=self.gpu_verdict)
            if (err := _decode_worker_error(ans)) is not None:
                exc = RuntimeError(err["error"])
                if err.get("error_code"): exc.code = err["error_code"]
                raise exc
            if isinstance(ans, dict) and isinstance(v := ans.get("gpu_verdict"), list) and len(v) == 2 and type(v[0]) is bool:
                self.gpu_verdict = v
            if not isinstance(ans, dict) or not isinstance(ans.get("renders"), list):
                raise RuntimeError("Background worker did not return batch render reports")
            from .headless_worker_helpers import refresh_scene_revision
            refresh_scene_revision(self.table, ans, pop_if_missing=True)
            return ans

    def _stop_worker(self, *, preempt=False):
        try: self.worker.stop(preempt=preempt)
        except TypeError:
            try: self.worker.stop()
            except Exception: pass  # noqa: BLE001
        except Exception: pass  # noqa: BLE001

    def stop(self, *, save_dirty=True, preempt=False):
        """Stop this worker; ``preempt=True`` or active ``busy`` kills immediately without pool reuse."""
        if not save_dirty:
            with self._state_lock:
                if self.closed: return
                self.closed = True
            return self._stop_worker(preempt=bool(preempt or self.busy))
        with self.lock:
            with self._state_lock:
                if self.closed: return
            if self.alive():
                try: _decode_worker_error(self.worker.request("save", READ_SECONDS, if_dirty=True))
                except Exception: pass  # noqa: BLE001
            with self._state_lock: self.closed = True
            self._stop_worker(preempt=bool(preempt or self.busy))
