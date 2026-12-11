# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Receipt cache, promotion queue, waiter parking, and delivery-response preparation for ``DirectChannels``.

Mixed into ``external_direct.DirectChannels``. No ``bpy`` at import.
"""

import json
import threading
import time

from .external_direct_format import _approval_state, _estimate_bytes

CALLS_KEPT = 1024
MAX_CACHE_BYTES = 16 * 1024 * 1024        # Total receipt payload cache bound (inline base64 views stay bounded).
EVICTED_KEPT = 65536


class _DirectDeliveryMixin:
    """Thread-safe receipt cache, deferred observation promotions, and delivery-time annotation helpers."""

    def _promotions_state(self):
        lock = getattr(self, "_direct_promotions_lock", None)
        if lock is None:
            lock = self._direct_promotions_lock = threading.Lock()
            self._direct_promotions = []
        return lock, self._direct_promotions

    def _queue_promotion(self, promote):
        if promote is None:
            return
        lock, items = self._promotions_state()
        with lock:
            items.append(promote)

    def _drain_direct_promotions(self):
        """Apply delivered observation promotions on the main thread before resolving the next call."""
        lock, items = self._promotions_state()
        with lock:
            if not items:
                return
            ready, items[:] = list(items), []
        for promote in ready:
            try:
                promote()
            except Exception:  # noqa: BLE001
                pass

    def _dlock(self):
        """Leaf lock guarding ``_direct_calls``, ``_direct_evicted``, ``_direct_cache_bytes``, and record fields.
        Never acquire ``_parts_lock`` or invoke ``work.complete`` / ``controller.*`` while holding this lock."""
        lock = getattr(self, "_direct_calls_lock", None)
        if lock is None:
            lock = self._direct_calls_lock = threading.RLock()
        return lock

    def _record_key(self, label, call_id):
        return (label, call_id)

    def _evict_key(self, key):
        on_evict = None
        with self._dlock():
            record = self._direct_calls.pop(key, None)
            if record is not None:
                size = int(record.get("bytes") or 0)
                self._direct_cache_bytes = max(0, getattr(self, "_direct_cache_bytes", 0) - size)
                on_evict = record.pop("on_evict", None)
            self._direct_evicted[key] = None
            while len(self._direct_evicted) > EVICTED_KEPT:
                self._direct_evicted.popitem(last=False)
        if callable(on_evict):
            try:
                on_evict()
            except Exception:  # noqa: BLE001
                pass

    def _trim_direct_cache(self):
        """Evict oldest finished records past either ``CALLS_KEPT`` or ``MAX_CACHE_BYTES``, skipping in-flight calls."""
        to_evict = []
        with self._dlock():
            if len(self._direct_calls) <= CALLS_KEPT and getattr(self, "_direct_cache_bytes", 0) <= MAX_CACHE_BYTES:
                return
            for oldest_key, oldest in list(self._direct_calls.items()):
                if (len(self._direct_calls) <= CALLS_KEPT
                        and getattr(self, "_direct_cache_bytes", 0) <= MAX_CACHE_BYTES):
                    break
                if not oldest.get("done"):
                    continue
                record = self._direct_calls.pop(oldest_key, None)
                if record is not None:
                    size = int(record.get("bytes") or 0)
                    self._direct_cache_bytes = max(0, getattr(self, "_direct_cache_bytes", 0) - size)
                    cb = record.pop("on_evict", None)
                    if callable(cb):
                        to_evict.append(cb)
                self._direct_evicted[oldest_key] = None
                while len(self._direct_evicted) > EVICTED_KEPT:
                    self._direct_evicted.popitem(last=False)
        for cb in to_evict:
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass

    def _remember_direct(self, key, record):
        with self._dlock():
            self._direct_calls[key] = record
        self._trim_direct_cache()

    def _prepare_delivery_response(self, record):
        """Build the response copy to hand to a waiter/poller, refreshing any deferred recovery
        annotation against LIVE barrier state (draining promotions ONLY on the main thread),
        applying controller redaction to refreshed fields, and preserving the delivered annotation
        for future idempotent replays."""
        with self._dlock():
            base = record.get("response")
            if base is None:
                return None
            annotate = record.get("annotate")
            table = record.get("table")
            controller = record.get("controller")
        if annotate is None:
            return dict(base)
        if threading.current_thread() is threading.main_thread():
            self._drain_direct_promotions()
        with self._dlock():
            base = record.get("response")
            if base is None:
                return None
            response = dict(base)
            annotate = record.get("annotate")
        if callable(annotate) and isinstance(response.get("result"), dict):
            orig_result = response["result"]
            try:
                annotate_status = getattr(annotate, "with_status", None)
                if callable(annotate_status):
                    refreshed, is_complete = annotate_status(orig_result, table=table)
                else:
                    refreshed = annotate(orig_result, table=table)
                    is_complete = bool(getattr(annotate, "last_complete", False))
                # Always redact BOTH recovery and recovery_requirements BEFORE comparing with orig_result
                # (a read with a payload-bound recovery hint may carry both); never re-encode non-recovery fields.
                redact = getattr(controller, "redact", None)
                if callable(redact):
                    for key_name in ("recovery", "recovery_requirements"):
                        if key_name in refreshed:
                            redacted_val = json.loads(
                                redact(json.dumps(refreshed[key_name], ensure_ascii=False, allow_nan=False))
                            )
                            if redacted_val != refreshed[key_name]:
                                if refreshed is orig_result:
                                    refreshed = dict(refreshed)
                                refreshed[key_name] = redacted_val
                changed_fields = tuple(
                    k for k in ("recovery", "recovery_requirements")
                    if refreshed.get(k) != orig_result.get(k)
                )
                changed = bool(changed_fields) or refreshed is not orig_result
                new_field_bytes = (
                    sum(_estimate_bytes(refreshed[k]) for k in changed_fields if k in refreshed)
                    if changed_fields else 0
                )
                response["result"] = refreshed
                orig_on_delivered = response.get("on_delivered")
                if callable(orig_on_delivered):
                    def deliver_with_persisted(cb=orig_on_delivered, rec=record, delivered_res=refreshed,
                                               complete_flag=is_complete, fields_changed=changed_fields,
                                               new_fbytes=new_field_bytes, did_change=changed):
                        if did_change:
                            needs_trim = False
                            with self._dlock():
                                cached = rec.get("response")
                                # Never let an earlier non-completing waiter overwrite a completing report
                                # that a concurrent poll already delivered, and compute size delta against
                                # the LIVE cached recovery fields so overlapping waiters never double-count.
                                if isinstance(cached, dict) and (complete_flag or not rec.get("delivered_complete")):
                                    if complete_flag:
                                        rec["delivered_complete"] = True
                                    old_res = cached.get("result")
                                    if fields_changed and isinstance(old_res, dict):
                                        old_fbytes = sum(_estimate_bytes(old_res[k]) for k in fields_changed if k in old_res)
                                        size_delta = new_fbytes - old_fbytes
                                    else:
                                        size_delta = 0
                                    cached["result"] = delivered_res
                                    if size_delta:
                                        rec["bytes"] = max(0, int(rec.get("bytes") or 0) + size_delta)
                                        rkey = self._record_key(rec["label"], rec["call_id"])
                                        if self._direct_calls.get(rkey) is rec:
                                            self._direct_cache_bytes = max(
                                                0, getattr(self, "_direct_cache_bytes", 0) + size_delta,
                                            )
                                            needs_trim = True
                            if needs_trim:
                                self._trim_direct_cache()
                        cb(complete_flag)
                    response["on_delivered"] = deliver_with_persisted
            except Exception:  # noqa: BLE001
                pass
        return response

    def _park_or_reply_direct(self, work, record, wait):
        """Atomically either complete ``work`` if ``record`` already finished, park it as a waiter, or reply pending."""
        with self._dlock():
            done = bool(record.get("done"))
            if not done and wait > 0:
                record["waiters"].append((work, time.monotonic() + wait))
                return
        if done:
            response = self._prepare_delivery_response(record)
            if response is not None:
                work.complete(response)
                return
        self._pending_reply(work, record)

    def _run_record_cleanup(self, record):
        """Invoke and clear any registered ``on_cleanup`` callback at most once (outside ``_dlock``)."""
        with self._dlock():
            cleanup = record.pop("on_cleanup", None)
        if cleanup is not None:
            try:
                cleanup()
            except Exception:  # noqa: BLE001
                pass

    def _finish_direct_record(self, record, response, *, promote=None, annotate=None):
        """Mark ``record`` finished atomically (safe from any thread), record cache bytes (including any
        undelivered recovery evidence retained by ``promote``), and wake waiters."""
        get_ev = getattr(promote, "get_retained_bytes", None)
        retained = int(get_ev() if callable(get_ev) else (getattr(promote, "retained_bytes", 0) or 0))
        rec_key = self._record_key(record["label"], record["call_id"])
        if promote is not None:
            def delivered_cb(was_complete=None, p=promote, rec=record, rkey=rec_key, ev_bytes=retained):
                def run_and_release():
                    try:
                        if was_complete is not None and getattr(p, "takes_complete_flag", False):
                            p(was_complete)
                        else:
                            p()
                    finally:
                        with self._dlock():
                            live_ev = getattr(p, "get_retained_bytes", None)
                            remaining_ev = int(live_ev() if callable(live_ev) else (getattr(p, "retained_bytes", 0) or 0))
                            if remaining_ev == 0:
                                rec["annotate"] = None
                            if ev_bytes and rec.get("evidence_bytes", 0) > remaining_ev:
                                drop = rec["evidence_bytes"] - remaining_ev
                                rec["evidence_bytes"] = remaining_ev
                                rec["bytes"] = max(0, int(rec.get("bytes") or 0) - drop)
                                # Only adjust aggregate cache total if record was not already evicted.
                                if self._direct_calls.get(rkey) is rec:
                                    self._direct_cache_bytes = max(0, getattr(self, "_direct_cache_bytes", 0) - drop)
                self._queue_promotion(run_and_release)
            response = dict(response, on_delivered=delivered_cb)
        size = _estimate_bytes({k: v for k, v in response.items() if k != "on_delivered"}) + retained
        with self._dlock():
            if record.get("done"):
                return False
            record["response"] = response
            record["annotate"] = annotate
            record["bytes"] = size
            record["evidence_bytes"] = retained
            self._direct_cache_bytes = getattr(self, "_direct_cache_bytes", 0) + size
            record["done"] = True
            record["finished"] = time.monotonic()
            waiters, record["waiters"] = list(record["waiters"]), []
        self._trim_direct_cache()
        for work, _deadline in waiters:
            if work.response is None:
                prepared = self._prepare_delivery_response(record) if annotate is not None else dict(response)
                if prepared is not None:
                    work.complete(prepared)
        return True

    def _complete_waiters(self, record):
        with self._dlock():
            waiters, record["waiters"] = list(record["waiters"]), []
        if not waiters:
            return
        for work, _deadline in waiters:
            if work.response is None:
                prepared = self._prepare_delivery_response(record)
                if prepared is not None:
                    work.complete(prepared)

    def _pending_reply(self, work, record):
        state, needs = _approval_state(record.get("controller"), record.get("pending_key"), record["tool"])
        payload = {"call_id": record["call_id"], "tool": record["tool"], "state": state}
        if record.get("part"):
            payload["part"] = record["part"]
        if needs:
            payload["needs"] = needs
        message = (f"{record['tool']} is waiting for approval in Angelo"
                   if state == "waiting_for_approval" else f"{record['tool']} is still running")
        self._reply(work, record.get("controller"), "pending", message, result=payload)
