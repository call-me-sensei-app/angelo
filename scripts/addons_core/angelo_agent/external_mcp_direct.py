# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MCP launcher's direct typed tools and parallel part tools (2.4.0), mixed into ``external_mcp.Server``.

Routes direct tool calls (``external_mcp_tools.DIRECT_NAMES``) and parallel part lifecycle calls
(``external_mcp_tools.PART_NAMES``) to either:

* an open ``mode="background"`` headless file worker (``external_background``) when active and the
  call targets the background session (no GUI needed, works even while Angelo GUI is open), or
* the running Angelo instance over the private local CLI socket (``command: "call"``), using a
  stable ``call_id`` and long-polling while ``code == "pending"`` (emitting ``notifications/progress``
  while waiting on human approval or long jobs, and stopping wait on ``notifications/cancelled``).

Inline view images returned by ``angelo_view`` / ``angelo_sculpt_view`` / ``angelo_sculpt_review``
are emitted as native MCP ``image`` content blocks alongside compact JSON metadata. Pure stdlib.
"""

import json
import time
import uuid

from .external_clients import AppRegistry
from .external_mcp_agent import NOT_OPEN, _agent_failure
from . import external_mcp_tools as _mcp_tools

SLICE_WAIT = 15.0        # Per-request long-poll slice while waiting on approval or long work.
MAX_DIRECT_WAIT = 600.0  # Total MCP launcher wait cap across long-poll slices (approval timeout governs in host).


def _direct_result(envelope, *, tool=None, arguments=None):
    """Turn a direct ``call`` envelope into an MCP tool result (native image blocks + JSON text)."""
    code = envelope.get("code")
    if code != "ok":
        if tool and (code == "invalid" or (isinstance(envelope.get("result"), dict)
                                           and envelope["result"].get("error_code") == "VALIDATION")):
            res = dict(envelope.get("result")) if isinstance(envelope.get("result"), dict) else {}
            if "recovery_hint" not in res:
                try:
                    from .agent_catalog_ux import build_recovery_hint
                    hint = build_recovery_hint(
                        tool, arguments, str(envelope.get("message") or res.get("error") or ""),
                        failed_operation=res.get("failed_operation"),
                    )
                    if hint:
                        res["recovery_hint"] = hint
                        envelope = dict(envelope, result=res)
                except Exception:  # noqa: BLE001
                    pass
        return _agent_failure(envelope)
    raw = envelope.get("result")
    value = dict(raw) if isinstance(raw, dict) else {"value": raw}
    content = []
    images = value.pop("images", None) if isinstance(value.get("images"), list) else None
    kept_images = []
    if images:
        for item in images:
            if isinstance(item, dict) and isinstance(item.get("data"), str) and isinstance(item.get("mimeType"), str):
                content.append({"type": "image", "data": item["data"], "mimeType": item["mimeType"]})
                meta = {k: v for k, v in item.items() if k != "data"}
                kept_images.append(meta)
        if kept_images:
            value["images"] = kept_images
    content.append({"type": "text", "text": json.dumps(value, ensure_ascii=False, separators=(",", ":"))})
    return {"content": content, "structuredContent": value, "isError": False}


class DirectTools:
    """Mixed into ``external_mcp.Server``: direct typed-tool and parallel-part MCP handlers."""

    def _call_request(self, args, wait):
        value = self.request({"command": "call", "args": args}, wait)
        if (value.get("code") == "unavailable" and AppRegistry(self.state).key(self.client)
                and value.get("toolset_version") is None and value.get("document") is None
                and not (value.get("call") or {}).get("state")):
            msg = str(value.get("message") or "")
            if "disconnected" not in msg and "does not match" not in msg:
                return {"code": "angelo_not_open",
                        "message": NOT_OPEN.format(reason=msg.rstrip(".") or "not running")}
        return value

    def direct(self, identity, name, arguments, params):
        """Run one direct Angelo tool or ``angelo_part_*`` lifecycle tool."""
        from . import headless_mcp_contract as _hmc
        active_mode = getattr(self, "_active_mode", lambda: "compact")()
        is_direct = (active_mode == "headless" and name in _hmc.HEADLESS_TOOL_SET) or name in _mcp_tools.DIRECT_NAMES
        call_args = dict(arguments) if isinstance(arguments, dict) else {}
        part = call_args.pop("part", None) if is_direct else None

        # If a --background file session is open (or recently expired without explicit close/reopen) and no GUI part
        # was named, route directly to it — never silently falling through an expired background session to the GUI.
        background = self._get_background() if hasattr(self, "_get_background") else getattr(self, "_background_session", None)
        if part is not None and active_mode == "headless":
            return _direct_result({
                "code": "not_available",
                "message": "Parallel part= routing requires Angelo's desktop host and is unavailable in --mode headless.",
            })
        if part is not None and (background is not None or getattr(self, "_background_expired", False)):
            return _direct_result({
                "code": "SESSION_MISMATCH",
                "message": ("Parallel part= targets Angelo's desktop window, not the active background file session. "
                            "Omit part= to act on the open background file, or call angelo_close_file first."),
            })
        if background is not None and part is None and is_direct:
            defer = getattr(self, "_defer_transport_delivery", None)
            if callable(defer) and defer():
                # Synchronize ONLY background worker calls (never angelo_stop) with any preceding
                # stdout send(..., on_sent=hook) so a follow-up edit sees finalized read credit.
                sync = getattr(self, "_sync_sent_delivery", None)
                if callable(sync):
                    sync()
                hooks = []
                envelope = self.background_call(name, call_args, deliver_out=hooks)
                if hooks and hasattr(self, "_register_delivery_hook"):
                    self._register_delivery_hook(identity, hooks[0])
                return _direct_result(envelope, tool=name, arguments=call_args)
            return _direct_result(self.background_call(name, call_args), tool=name, arguments=call_args)
        if part is None and is_direct and getattr(self, "_background_expired", False):
            return _direct_result({
                "code": "no_file",
                "message": ("The background file session ended (idle timeout or disconnected); call angelo_open_file "
                            "to open a file again, or call angelo_close_file to switch back to Angelo's open window."),
            })
        if part is None and active_mode == "headless":
            return _direct_result({
                "code": "no_file",
                "message": ("No background .blend session is open in --mode headless; call angelo_open_file first "
                            "(a non-existent .blend path lazily creates a new blank scene)."),
            })

        call_id = uuid.uuid4().hex
        deadline = time.monotonic() + MAX_DIRECT_WAIT
        polls = 0
        wire_args = {"tool": name, "arguments": call_args, "id": call_id}
        if part is not None:
            wire_args["part"] = part

        while True:
            if self._cancelled_request(identity):
                return None
            remaining = max(0.0, deadline - time.monotonic())
            slice_wait = round(min(SLICE_WAIT, remaining), 3)
            envelope = self._call_request(dict(wire_args, wait=slice_wait), slice_wait)
            if self._cancelled_request(identity):
                return None
            if envelope.get("code") != "pending":
                return _direct_result(envelope, tool=name, arguments=call_args)
            if time.monotonic() >= deadline:
                return _agent_failure(envelope)
            polls += 1
            result = envelope.get("result") if isinstance(envelope.get("result"), dict) else {}
            state = result.get("state") or "running"
            progress = (f"Waiting for your approval in Angelo: {name}"
                        if state == "waiting_for_approval" else f"Running {name} in Angelo...")
            self._progress(params, polls, progress)
