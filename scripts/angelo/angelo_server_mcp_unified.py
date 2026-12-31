# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified 12-tool headless MCP adapter for ``scripts/angelo/angelo_server_mcp.py``.

Exposes the exact same canonical 12 ``angelo_*`` tool contract as desktop/local
``angelo_mcp.py --mode headless`` (``headless_mcp_contract.HEADLESS_TOOL_NAMES``) over an
``angelo-server`` HTTP endpoint, with safe save-back on close, confined downloads, dead-session
recovery, and cross-platform validation across macOS, Windows, and Linux.
"""

import json
import os
from pathlib import Path
import re
import sys
import threading

_ADDONS_CORE = Path(__file__).resolve().parents[1] / "addons_core"
_OPEN_ALLOWED_KEYS = frozenset({"file", "mode", "output", "in_place", "preview", "include_signatures", "studios", "profile"})
_WINDOWS_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", *(f"COM{n}" for n in range(10)), *(f"LPT{n}" for n in range(10))})
_VALID_TOOL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,95}$")
_STANDALONE_SRV_EXTRA = frozenset({
    "angelo_server_health", "angelo_server_upload", "angelo_server_download", "angelo_server_run",
    "angelo_server_submit_job", "angelo_server_job_status", "angelo_server_job_cancel",
    "angelo_server_recook", "angelo_server_session_manage", "angelo_server_conform", "angelo_server_frame_store",
})
_STANDALONE_BG_DIRECT = frozenset({
    "angelo_agent_capabilities", "angelo_apply_batch", "angelo_apply_recipe", "angelo_blend_file",
    "angelo_blender_api", "angelo_create_cube", "angelo_engine_check", "angelo_expand_recipe",
    "angelo_game_ready_check", "angelo_inspect_scene", "angelo_job_start", "angelo_measure",
    "angelo_query", "angelo_read_data", "angelo_scene_delta", "angelo_scene_object", "angelo_scene_program",
    "angelo_scene_relationships", "angelo_scene_search", "angelo_scene_settings", "angelo_scene_verify",
    "angelo_set_transform", "angelo_skeleton_check", "angelo_view", "angelo_web_check",
    "angelo_blockout_video", "angelo_cloth_sim", "angelo_mesh_to_hair", "angelo_batch_rig_export",
})
_STANDALONE_MUTATING = frozenset({
    "angelo_apply_batch", "angelo_apply_recipe", "angelo_create_cube", "angelo_scene_program", "angelo_set_transform",
    "angelo_import_file", "angelo_blockout_video", "angelo_cloth_sim", "angelo_mesh_to_hair", "angelo_batch_rig_export",
})
_CALL_TOOL_SCHEMA = {
    "type": "object", "required": ["tool"], "additionalProperties": False,
    "properties": {"tool": {"type": "string"}, "arguments": {"type": "object"}},
}


def _load_contract():
    """Import ``headless_mcp_contract`` from the sibling Angelo tree when present, else standalone fallback."""
    if _ADDONS_CORE.is_dir():
        norm_dir = os.path.normcase(str(_ADDONS_CORE))
        if not any(os.path.normcase(p) == norm_dir for p in sys.path):
            sys.path.insert(0, str(_ADDONS_CORE))
        from angelo_agent import external_mcp_tools, headless_mcp_contract, mcp_tool_routing, studio_profiles, v330_tools_registry
        hd = external_mcp_tools.app_tools("headless")
        tools = [dict(t) for t in hd["tools"]]
        for t in tools:
            if t.get("name") == "angelo_close_file":
                sch = json.loads(json.dumps(t.get("inputSchema") or {"type": "object", "properties": {}, "additionalProperties": False}))
                sch.setdefault("properties", {})["discard"] = {"type": "boolean"}
                t["inputSchema"] = sch
        return {
            "tools": tools, "instructions": hd["instructions"],
            "names": headless_mcp_contract.HEADLESS_TOOL_SET,
            "core_card": headless_mcp_contract.build_core_signature_card,
            "attach_sigs": studio_profiles.attach_open_file_signatures,
            "validate_studios": studio_profiles.extract_requested_profiles,
            "compact_kinds": headless_mcp_contract.compact_kind_signatures,
            "catalog_exec": v330_tools_registry.execute_catalog_search,
            "catalog_validate": v330_tools_registry.validate_v330_tool,
            "routing": mcp_tool_routing,
        }
    names = (
        "angelo_open_file", "angelo_file_status", "angelo_close_file", "angelo_query", "angelo_measure",
        "angelo_view", "angelo_scene_program", "angelo_action_catalog_search", "angelo_call_tool",
        "angelo_job_start", "angelo_import_file", "angelo_export_file",
    )
    tools = [
        {"name": n, "description": f"Unified headless Angelo tool ({n}) over angelo-server.",
         "inputSchema": (dict(_CALL_TOOL_SCHEMA) if n == "angelo_call_tool"
                         else {"type": "object", "properties": {"discard": {"type": "boolean"}}, "additionalProperties": False} if n == "angelo_close_file"
                         else {"type": "object", "properties": {}, "additionalProperties": True})}
        for n in names
    ]
    return {
        "tools": tools,
        "instructions": (
            "Angelo unified headless MCP bridge over angelo-server (12 canonical angelo_* tools). "
            "Angelo Studios beyond stock Blender: Anime/VRoid/VRM, 4-track Hair (stylized_hair_*, hair_*), "
            "Cloth/Garment, Unreal 5.9 (ANGELO_UNREAL; no Epic binaries), OpenPBR/CAD/Sim (FEATURES). "
            "Use angelo_action_catalog_search(scope='ACTION'|'TOOL'|'NODE_TYPE'|'FEATURE', family_index=true) to discover studios, "
            "and invoke unlisted tools via angelo_call_tool."
        ),
        "names": frozenset(names), "core_card": lambda: "", "attach_sigs": None, "validate_studios": None,
        "compact_kinds": None, "catalog_exec": None, "catalog_validate": None, "routing": None,
    }


def _is_macos_os_root_symlink(path_obj):
    if sys.platform != "darwin" or not path_obj.is_absolute() or len(path_obj.parts) != 2:
        return False
    try:
        return path_obj.is_symlink() and os.readlink(path_obj) in ("private/tmp", "private/var", "private/etc")
    except OSError:
        return False


def _reject_symlink_ancestors(path, stop_at=None):
    """Refuse symlinks/junctions inside ``stop_at`` (when given), else on leaf and immediate parent (3-OS safe)."""
    if stop_at is None:
        for cand in (path, path.parent):
            if (cand.is_symlink() or getattr(cand, "is_junction", lambda: False)()) and not _is_macos_os_root_symlink(cand):
                raise ValueError(f"Path must not traverse or target a symlink: {path.name!r}")
        return
    cur = path
    root = stop_at.resolve()
    while True:
        if (cur.is_symlink() or getattr(cur, "is_junction", lambda: False)()) and not _is_macos_os_root_symlink(cur):
            raise ValueError(f"Path must not traverse or target a symlink: {path.name!r}")
        if cur == stop_at or cur.resolve() == root or cur == cur.parent:
            break
        cur = cur.parent


def _reject_private_path(path_obj):
    """Reject Angelo private state/config directories on local upload/download paths."""
    if _ADDONS_CORE.is_dir():
        try:
            norm_dir = os.path.normcase(str(_ADDONS_CORE))
            if not any(os.path.normcase(p) == norm_dir for p in sys.path):
                sys.path.insert(0, str(_ADDONS_CORE))
            from angelo_agent import external_background_paths as _ebp
            env_sd = os.environ.get("ANGELO_STATE_DIR", "").strip() or None
            if _ebp._is_private_path(path_obj, state_directory=env_sd):
                raise ValueError(f"Path inside Angelo private state folder is not allowed: {path_obj.name!r}")
            return
        except ImportError:
            pass
    resolved = path_obj.resolve(strict=False)
    env_state = os.environ.get("ANGELO_STATE_DIR", "").strip()
    if env_state:
        try:
            resolved.relative_to(Path(env_state).expanduser().resolve(strict=False))
            raise ValueError(f"Path inside Angelo private state folder is not allowed: {path_obj.name!r}")
        except ValueError as err:
            if "private state folder" in str(err):
                raise
    parts = [p.lower() for p in resolved.parts]
    for seg in parts:
        if seg in ("angelo-agent", "angelo_agent", "toonlab-agent"):
            raise ValueError(f"Path inside Angelo private state folder is not allowed: {path_obj.name!r}")


def resolve_confined_output(root_dir, raw_output, *, overwrite=False):
    """Confine a relative export/save-back path strictly inside ``root_dir`` with no traversal, ADS, or symlinks."""
    text = str(raw_output or "").strip()
    if not text or "\0" in text:
        raise ValueError("Output path must be a non-empty relative path")
    norm = text.replace("\\", "/")
    if norm.startswith("/") or norm.startswith("//") or ":" in norm:
        raise ValueError(f"Output path must be relative to the opened .blend directory: {raw_output!r}")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(f"Output path must not contain traversal segments: {raw_output!r}")
    for seg in parts:
        if seg.split(".", 1)[0].rstrip(" .").upper() in _WINDOWS_RESERVED:
            raise ValueError(f"Output path uses reserved device name: {seg!r}")
    root = Path(root_dir).expanduser().resolve()
    dest = root.joinpath(*parts)
    _reject_symlink_ancestors(dest, root)
    try:
        dest.resolve().relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Output path escapes source directory: {raw_output!r}") from exc
    if not overwrite and os.path.lexists(dest):
        raise ValueError(f"Output file already exists (pass overwrite=true to replace): {dest.name!r}")
    return dest


def _choose_working_copy(source_path, stem_override=None):
    parent, stem = source_path.parent, stem_override or f"{source_path.stem}.angelo_work"
    cand = parent / f"{stem}.blend"
    if not os.path.lexists(cand):
        return cand
    for idx in range(2, 1000):
        cand = parent / f"{stem}_{idx}.blend"
        if not os.path.lexists(cand):
            return cand
    raise ValueError(f"Could not allocate a unique working copy beside {source_path.name!r}")


def _safe_default_work_dir():
    for raw in (os.environ.get("ANGELO_MCP_WORKDIR", "").strip(), str(Path.cwd())):
        if not raw:
            continue
        try:
            p = Path(raw).expanduser()
            if p.is_absolute() and p.is_dir() and p != p.parent and os.access(p, os.W_OK):
                _reject_symlink_ancestors(p)
                _reject_private_path(p)
                return p.resolve()
        except (OSError, ValueError):
            continue
    return None


def _extract_session_meta(created):
    """Read both real ``angelo-server`` nested ``{session:{session_id,preview_url}}`` and flat shapes."""
    if not isinstance(created, dict):
        return None, None
    sess = created.get("session") if isinstance(created.get("session"), dict) else {}
    sid = created.get("session_id") or sess.get("session_id")
    preview_url = created.get("preview_url") or sess.get("preview_url")
    return (str(sid).strip() if sid else None), preview_url


def _extract_download_url(res):
    """Read both flat ``download_url`` and nested ``result.download_url`` returned by real ``angelo-server``."""
    if not isinstance(res, dict):
        return None
    nested = res.get("result") if isinstance(res.get("result"), dict) else {}
    url = res.get("download_url") or nested.get("download_url")
    return str(url).strip() if url else None


def _is_session_lost_error(res):
    if not isinstance(res, dict) or res.get("ok") is not False:
        return False
    code = str(res.get("error_code") or "").upper()
    msg = str(res.get("error") or "").lower()
    status = res.get("status") if res.get("status") is not None else res.get("http_status")
    return (code in ("SESSION_CLOSED", "SESSION_EXPIRED")
            or "session not found" in msg or "session is closed" in msg or "session closed" in msg
            or (status == 404 and code == "NOT_FOUND" and "job" not in msg))


def _validate_call_tool_fallback(args):
    if not isinstance(args, dict):
        raise ValueError("angelo_call_tool arguments must be a JSON object")
    extra = sorted(set(args) - {"tool", "arguments"})
    if extra:
        raise ValueError(f"Unexpected arguments for angelo_call_tool: {', '.join(str(k)[:48] for k in extra[:6])}")
    raw_tool = args.get("tool")
    if not isinstance(raw_tool, str) or not _VALID_TOOL_RE.fullmatch(raw_tool.strip()):
        raise ValueError("angelo_call_tool requires a valid 'tool' name matching [A-Za-z][A-Za-z0-9_]{0,95}")
    target = raw_tool.strip()
    if target == "angelo_call_tool":
        raise ValueError("angelo_call_tool cannot invoke itself recursively")
    raw_args = args.get("arguments")
    if raw_args is None:
        return target, {}
    if isinstance(raw_args, str) and raw_args.strip().startswith("{"):
        def _reject_const(tok):
            raise ValueError(f"Invalid JSON constant {tok!r} in angelo_call_tool arguments")
        parsed = json.loads(raw_args, parse_constant=_reject_const)
        if isinstance(parsed, dict):
            return target, parsed
    if not isinstance(raw_args, dict):
        raise ValueError("angelo_call_tool 'arguments' must be a JSON object when provided")
    return target, dict(raw_args)


class UnifiedServerBridge:
    """Stateful session binding translating the 12 canonical ``angelo_*`` tools to ``angelo-server`` HTTP."""

    def __init__(self, call_server_fn):
        self._call = call_server_fn
        self._lock = threading.Lock()
        self._opening = False
        self.session_id = self.source_file = self.save_target = self.preview_url = self._work_dir = self._saved_target_path = None
        self.in_place = self.created_new = self._auto_default = self._dirty = False
        self._contract = None

    def contract(self):
        if self._contract is None:
            self._contract = _load_contract()
        return self._contract

    def tools(self): return self.contract()["tools"]
    def instructions(self): return self.contract()["instructions"]
    def handles(self, name): return name in self.contract()["names"]

    def _active_state(self):
        with self._lock:
            return self.session_id, self.source_file, self.save_target, self.in_place, self.created_new, self._work_dir

    def _clear_state(self):
        with self._lock:
            self.session_id = self.source_file = self.save_target = self.preview_url = self._work_dir = self._saved_target_path = None
            self.in_place = self.created_new = self._auto_default = self._dirty = False

    def _maybe_session_lost(self, res):
        if _is_session_lost_error(res):
            self._clear_state()
            return {"ok": False, "code": "session_lost",
                    "error": "The remote angelo-server session expired or closed; any unsaved changes were lost. Open or start a new session."}
        return res

    def _open_file(self, args, _srv):
        extra = sorted(set(args) - _OPEN_ALLOWED_KEYS)
        if extra:
            return {"ok": False, "code": "invalid", "error": f"angelo_open_file in unified server mode does not accept: {', '.join(extra)}"}
        mode = str(args.get("mode") or "background").strip().lower()
        if mode not in ("background", "auto"):
            return {"ok": False, "code": "not_available", "error": f"mode={mode!r} is unavailable on angelo-server; use mode='background'."}
        raw_file = str(args.get("file") or "").strip()
        if not raw_file:
            return {"ok": False, "code": "invalid", "error": "angelo_open_file requires a local .blend file path"}
        in_place = args.get("in_place", False)
        if not isinstance(in_place, bool):
            return {"ok": False, "code": "invalid", "error": "'in_place' must be a boolean"}
        raw_out = args.get("output")
        if in_place and raw_out:
            return {"ok": False, "code": "invalid", "error": "Specify either in_place=true or output, not both"}
        val_studios = self.contract().get("validate_studios")
        if callable(val_studios) and ("studios" in args or "profile" in args):
            try:
                val_studios(args)
            except ValueError as err:
                return {"ok": False, "code": "invalid", "error": str(err)}
        source_p = Path(raw_file).expanduser()
        if source_p.suffix.lower() != ".blend":
            return {"ok": False, "code": "invalid", "error": "angelo_open_file requires a .blend file path"}
        created_new = not source_p.is_file()
        try:
            _reject_symlink_ancestors(source_p)
            _reject_private_path(source_p)
            if in_place:
                save_target = source_p
            elif raw_out:
                out_p = Path(str(raw_out)).expanduser()
                if out_p.suffix.lower() != ".blend":
                    raise ValueError("output must end with .blend")
                save_target = out_p if out_p.is_absolute() else resolve_confined_output(source_p.parent, raw_out, overwrite=False)
                _reject_symlink_ancestors(save_target)
                _reject_private_path(save_target)
                if os.path.lexists(save_target):
                    raise ValueError(f"output file already exists: {save_target.name!r}")
            elif created_new:
                save_target = source_p
            else:
                save_target = _choose_working_copy(source_p)
        except ValueError as err:
            return {"ok": False, "code": "invalid", "error": str(err)}

        stale_auto_sid = None
        with self._lock:
            if self.session_id is not None and self._auto_default and not self._dirty and not self._opening:
                stale_auto_sid = self.session_id
                self.session_id = self.source_file = self.save_target = self.preview_url = self._work_dir = None
                self.in_place = self.created_new = self._auto_default = self._dirty = False
            if self.session_id is not None or self._opening:
                return {"ok": False, "code": "busy", "error": "A headless session is already open or opening; call angelo_close_file first."}
            self._opening = True
        try:
            if stale_auto_sid is not None:
                try: _srv("angelo_server_session_close", {"session_id": stale_auto_sid, "keep_workspace": False})
                except Exception: pass  # noqa: BLE001
            create_args = {"agent": False, "preview": bool(args.get("preview", False))}
            if not created_new:
                up = _srv("angelo_server_upload", {"file_path": str(source_p)})
                if not up.get("ok"): return up
                create_args["upload_id"] = up.get("upload_id")
            created = _srv("angelo_server_session_create", create_args)
            if not created.get("ok"): return created
            sid, preview_url = _extract_session_meta(created)
            if not sid:
                return {"ok": False, "code": "unavailable", "error": "angelo-server session create returned no session_id"}
            with self._lock:
                self.session_id, self.source_file, self.save_target = sid, str(source_p), str(save_target)
                self._work_dir, self.in_place, self.created_new = str(source_p.parent.resolve()), bool(in_place), created_new
                self.preview_url, self._auto_default, self._dirty = preview_url, False, False
            out = {"ok": True, "mode": "background", "backend": "angelo-server", "session_id": sid,
                   "file": str(source_p), "working_file": str(save_target), "in_place": bool(in_place), "alive": True}
            if created_new: out["created_new"] = True
            if preview_url: out["live_preview_url"] = preview_url
            if args.get("include_signatures", True) is not False or args.get("studios") or args.get("profile"):
                attach = self.contract().get("attach_sigs")
                if callable(attach): attach(out, args)
                elif args.get("include_signatures", True) is not False and (card := self.contract()["core_card"]()):
                    out["action_signatures"] = card
            return out
        finally:
            with self._lock: self._opening = False

    def _close_file(self, _srv, *, discard=False):
        sid, source_file, save_target, in_place, created_new, work_dir = self._active_state()
        with self._lock:
            is_dirty, is_auto, prev_saved = self._dirty, self._auto_default, self._saved_target_path
        if discard:
            closed = self._maybe_session_lost(_srv("angelo_server_session_close", {"session_id": sid, "keep_workspace": False}))
            if closed.get("code") == "session_lost": return dict(closed, saved_to=None, discarded=True)
            if not closed.get("ok"): return dict(closed, saved_to=None)
            self._clear_state()
            return {"ok": True, "closed": source_file, "saved_to": None, "discarded": True, "created_new": created_new,
                    "session_id": sid, "mode": "background", "backend": "angelo-server"}
        if not save_target and is_auto and is_dirty:
            if work_dir:
                try: save_target = str(_choose_working_copy(Path(work_dir) / "angelo_session.blend", stem_override="angelo_session"))
                except ValueError as err: return {"ok": False, "code": "save_failed", "error": str(err)}
            elif not discard:
                return {"ok": False, "code": "save_failed",
                        "error": f"Refusing to discard dirty auto-opened session {sid}: no writable local workspace (set ANGELO_MCP_WORKDIR) to save-back; export first or pass discard=true."}
        saved_to = prev_saved if (prev_saved and not is_dirty) else None
        if save_target and saved_to is None:
            target_p = Path(save_target)
            exp = self._maybe_session_lost(_srv("angelo_server_session_export", {
                "session_id": sid, "export_format": "BLEND", "output_path": target_p.name,
            }))
            if exp.get("code") == "session_lost": return exp
            dl_url = _extract_download_url(exp)
            if not exp.get("ok") or not dl_url:
                return {"ok": False, "code": "save_failed",
                        "error": f"Refusing to discard remote session {sid}: failed to export .blend for save-back ({exp.get('error') or 'no download_url'}). Session remains open."}
            allow_ow = bool(in_place or (prev_saved and os.path.normcase(str(prev_saved)) == os.path.normcase(str(target_p))))
            dl = _srv("angelo_server_download", {"download_url": dl_url, "output_path": str(target_p), "overwrite": allow_ow})
            if not dl.get("ok"):
                return {"ok": False, "code": "save_failed",
                        "error": f"Refusing to close remote session {sid}: failed to write local save-back to {target_p}: {dl.get('error')}. Session remains open."}
            saved_to = dl.get("output_path") or str(target_p)
            with self._lock:
                self._saved_target_path, self._dirty = saved_to, False
        closed = self._maybe_session_lost(_srv("angelo_server_session_close", {"session_id": sid, "keep_workspace": False}))
        if closed.get("code") == "session_lost": return dict(closed, saved_to=saved_to)
        if not closed.get("ok"): return dict(closed, saved_to=saved_to)
        self._clear_state()
        return {"ok": True, "closed": source_file, "saved_to": saved_to, "created_new": created_new,
                "session_id": sid, "mode": "background", "backend": "angelo-server"}

    def _auto_open_blank(self, _srv):
        if str(os.environ.get("ANGELO_P1_ZERO_LIFECYCLE", "1")).strip().lower() in ("0", "false", "no", "off"):
            return None, None
        with self._lock:
            if self.session_id is not None or self._opening: return self.session_id, None
            self._opening = True
        try:
            created = _srv("angelo_server_session_create", {"agent": False, "preview": False})
            if not created.get("ok"): return None, created
            sid, preview_url = _extract_session_meta(created)
            if not sid: return None, {"ok": False, "code": "unavailable", "error": "angelo-server returned no session_id"}
            wdir = _safe_default_work_dir()
            with self._lock:
                self.session_id, self.source_file, self.save_target = sid, None, None
                self._work_dir = str(wdir) if wdir else None
                self.in_place, self.created_new, self.preview_url = False, True, preview_url
                self._auto_default, self._dirty = True, False
            routing = self.contract().get("routing")
            meta = {"auto_opened": True, "default_blank": True, "session_id": sid, "created_new": True}
            if routing is not None: meta["discovery"] = routing.auto_open_discovery_summary()
            return sid, meta
        finally:
            with self._lock: self._opening = False

    def _call_extra_tool(self, args, _srv, base_url, token, agent_token, allow_insecure_http):
        routing = self.contract().get("routing")
        try:
            target_tool, target_args = (routing.validate_call_tool_args(args) if routing is not None else _validate_call_tool_fallback(args))
        except ValueError as err:
            return {"ok": False, "code": "invalid", "error": str(err)}
        if self.handles(target_tool):
            return self.call(target_tool, target_args, base_url, token=token, agent_token=agent_token, allow_insecure_http=allow_insecure_http)
        srv_extra = routing.UNIFIED_SERVER_EXTRA_TOOLS if routing is not None else _STANDALONE_SRV_EXTRA
        if target_tool in srv_extra:
            if target_tool == "angelo_server_download":
                _sid, src_f, _st, _ip, _cn, wdir = self._active_state()
                root_dir = Path(src_f).expanduser().parent if src_f else (Path(wdir) if wdir else _safe_default_work_dir())
                if root_dir is None:
                    return {"ok": False, "code": "invalid", "error": "No valid local workspace directory for confined download"}
                raw_ow = target_args.get("overwrite", False)
                if not isinstance(raw_ow, bool):
                    return {"ok": False, "code": "invalid", "error": "'overwrite' must be a boolean"}
                try:
                    dest = resolve_confined_output(root_dir, target_args.get("output_path"), overwrite=raw_ow)
                    _reject_private_path(dest)
                except ValueError as err:
                    return {"ok": False, "code": "invalid", "error": str(err)}
                return _srv("angelo_server_download", dict(target_args, output_path=str(dest), overwrite=raw_ow))
            if target_tool == "angelo_server_upload":
                up_p = Path(str(target_args.get("file_path") or "")).expanduser()
                try:
                    _reject_symlink_ancestors(up_p)
                    _reject_private_path(up_p)
                except ValueError as err:
                    return {"ok": False, "code": "invalid", "error": str(err)}
                return _srv("angelo_server_upload", target_args)
            srv_sess = routing.UNIFIED_SERVER_SESSION_TOOLS if routing is not None else frozenset({"angelo_server_session_manage"})
            cur_sid = self._active_state()[0]
            if target_tool in srv_sess and not target_args.get("session_id") and cur_sid:
                target_args = dict(target_args, session_id=cur_sid)
            raw_res = _srv(target_tool, target_args)
            # Only treat session-loss errors as wiping THIS bridge's session when the call targeted cur_sid.
            if target_tool in srv_sess and cur_sid and target_args.get("session_id") == cur_sid:
                return self._maybe_session_lost(raw_res)
            return raw_res
        bg_direct = (routing.headless_background_direct_tools() | routing.SERVER_SESSION_EXTRA_NAMES) if routing is not None else _STANDALONE_BG_DIRECT
        if target_tool in bg_direct:
            sid = self._active_state()[0]
            auto_meta = None
            if sid is None:
                sid, opened_meta = self._auto_open_blank(_srv)
                if sid is None:
                    return opened_meta if (isinstance(opened_meta, dict) and opened_meta.get("ok") is False) else {
                        "ok": False, "code": "no_file", "error": "No headless session is open; call angelo_open_file first."}
                auto_meta = opened_meta
            muts = routing.headless_background_mutating_tools() if routing is not None else _STANDALONE_MUTATING
            if target_tool in muts:
                with self._lock: self._dirty = True
            res = self._maybe_session_lost(_srv("angelo_server_session_tool", {"session_id": sid, "tool": target_tool, "arguments": target_args}))
            if auto_meta and isinstance(res, dict) and res.get("ok") is not False:
                res = dict(res, session_opened=auto_meta)
            return res
        hint = routing.headless_unavailable_hint(target_tool, server_unified=True) if routing is not None else "Call angelo_action_catalog_search(scope='TOOL') for supported tools."
        return {"ok": False, "code": "not_available", "error": f"{target_tool} is unavailable in unified headless server mode. {hint}", "use_instead": hint}

    def call(self, name, args, base_url, token="", *, agent_token="", allow_insecure_http=None):
        args = dict(args) if isinstance(args, dict) else {}
        def _srv(srv_tool, srv_args):
            return self._call(srv_tool, srv_args, base_url, token=token, agent_token=agent_token, allow_insecure_http=allow_insecure_http)

        if name == "angelo_action_catalog_search":
            kinds, compact_fn = args.get("kinds"), self.contract().get("compact_kinds")
            wants_full = bool(args.get("include_schema")) or (args.get("compact") is False)
            if isinstance(kinds, list) and kinds and callable(compact_fn) and not wants_full: return compact_fn(kinds)
            scope = str(args.get("scope") or "ACTION").strip().upper()
            cat_exec, cat_val, routing = self.contract().get("catalog_exec"), self.contract().get("catalog_validate"), self.contract().get("routing")
            if callable(cat_exec) and callable(cat_val) and scope != "NODE_TYPE":
                try: validated = cat_val("angelo_action_catalog_search", args)
                except ValueError as err: return {"ok": False, "code": "invalid", "error": str(err)}
                tctx = routing.mode_tool_catalog_context("headless", server_unified=True) if (routing is not None and scope == "TOOL") else None
                return cat_exec(validated, tool_context=tctx)
            try: lim = max(1, min(20, int(args.get("limit") if args.get("limit") is not None else 6)))
            except (TypeError, ValueError): return {"ok": False, "code": "invalid", "error": "limit must be an integer"}
            fwd = {"query": str(args.get("query") or ""), "limit": lim, "mode": "unified"}
            for key in ("queries", "scope", "family_index", "category", "compact", "include_schema"):
                if key in args and args[key] is not None: fwd[key] = args[key]
            return _srv("angelo_server_catalog", fwd)

        if name == "angelo_call_tool":
            return self._call_extra_tool(args, _srv, base_url, token, agent_token, allow_insecure_http)
        if name == "angelo_open_file":
            return self._open_file(args, _srv)
        if name == "angelo_scene_program" and self.contract().get("routing") is not None:
            try:
                from angelo_agent.agent_catalog_ux import is_pure_catalog_program, run_pure_catalog_program
                if is_pure_catalog_program(args):
                    tctx = self.contract()["routing"].mode_tool_catalog_context("headless", server_unified=True)
                    return run_pure_catalog_program(args, tool_context=tctx)
            except ImportError:
                pass

        sid, source_file, save_target, _in_place, _created_new, work_dir = self._active_state()
        auto_meta = None
        if sid is None and name not in ("angelo_file_status", "angelo_close_file"):
            sid, opened_meta = self._auto_open_blank(_srv)
            if sid is None:
                return opened_meta if (isinstance(opened_meta, dict) and opened_meta.get("ok") is False) else {
                    "ok": False, "code": "no_file", "error": "No headless session is open; call angelo_open_file first."}
            auto_meta = opened_meta
            sid, source_file, save_target, _in_place, _created_new, work_dir = self._active_state()
        if sid is None:
            return {"ok": False, "code": "no_file", "error": "No headless session is open; call angelo_open_file first."}
        if name in ("angelo_scene_program", "angelo_import_file"):
            with self._lock: self._dirty = True
        if name == "angelo_file_status":
            st = self._maybe_session_lost(_srv("angelo_server_session_manage", {"action": "status", "session_id": sid}))
            return st if not st.get("ok") else dict(st, mode="background", backend="angelo-server", file=source_file, working_file=save_target, session_id=sid)
        if name == "angelo_close_file":
            raw_disc = args.get("discard", False)
            if not isinstance(raw_disc, bool):
                return {"ok": False, "code": "invalid", "error": "'discard' must be a boolean"}
            return self._close_file(_srv, discard=raw_disc)
        if name == "angelo_import_file":
            raw_file = str(args.get("file") or "").strip()
            if not raw_file: return {"ok": False, "code": "invalid", "error": "angelo_import_file requires file"}
            local_p = Path(raw_file).expanduser()
            if local_p.is_file():
                try:
                    _reject_symlink_ancestors(local_p); _reject_private_path(local_p)
                except ValueError as err:
                    return {"ok": False, "code": "invalid", "error": str(err)}
                up = _srv("angelo_server_upload", {"file_path": str(local_p)})
                if not up.get("ok"): return up
                uid = up.get("upload_id")
                if not uid:
                    return {"ok": False, "code": "unavailable", "error": "angelo_server_upload returned no upload_id"}
                imp_args = {"upload_id": uid, **{k: args[k] for k in ("format", "scale", "max_objects", "max_vertices") if args.get(k) is not None}}
                return self._maybe_session_lost(_srv("angelo_server_session_tool", {
                    "session_id": sid, "tool": "angelo_import_file", "arguments": imp_args,
                }))
            op_params = {"path": raw_file, **{k: args[k] for k in ("format", "scale", "max_objects", "max_vertices") if args.get(k) is not None}}
            return self._maybe_session_lost(_srv("angelo_server_session_tool", {
                "session_id": sid, "tool": "angelo_scene_program",
                "arguments": {"mode": "APPLY", "operations": [{"kind": "asset_import", "target": None, "parameters": op_params}]},
            }))
        if name == "angelo_export_file":
            raw_ow = args.get("overwrite", False)
            if not isinstance(raw_ow, bool):
                return {"ok": False, "code": "invalid", "error": "'overwrite' must be a boolean"}
            export_root = Path(source_file).expanduser().parent if source_file else (Path(work_dir) if work_dir else None)
            dest = None
            if args.get("output"):
                if export_root is None:
                    return {"ok": False, "code": "invalid", "error": "No writable local workspace (set ANGELO_MCP_WORKDIR) to write exported output file"}
                try:
                    dest = resolve_confined_output(export_root, args["output"], overwrite=raw_ow)
                    _reject_private_path(dest)
                except ValueError as err: return {"ok": False, "code": "invalid", "error": str(err)}
            exp_args = {"session_id": sid}
            if args.get("target"): exp_args["target"] = args["target"]
            if args.get("format"): exp_args["export_format"] = args["format"]
            if args.get("output"): exp_args["output_path"] = Path(str(args["output"])).name
            if args.get("selection_only"): exp_args["selection_only"] = True
            res = self._maybe_session_lost(_srv("angelo_server_session_export", exp_args))
            if not res.get("ok"): return res
            dl_url = _extract_download_url(res)
            if dl_url and dest is not None:
                dl = _srv("angelo_server_download", {"download_url": dl_url, "output_path": str(dest), "overwrite": raw_ow})
                if not dl.get("ok"): return dl
                res = dict(res, local_output_path=dl.get("output_path"), local_bytes=dl.get("bytes"))
            return res

        if name == "angelo_scene_program" and args.get("zones") is not None:
            try:
                from angelo_agent import mars_mycelium
                base_args = {k: v for k, v in args.items() if k not in ("zones", "palette", "auto_ground_z", "bounds_mode", "max_workers")}
                args = mars_mycelium.compile_spatial_zones(
                    args["zones"], palette=args.get("palette"), max_workers=int(args.get("max_workers") or 4),
                    base_args=base_args, auto_ground_z=bool(args.get("auto_ground_z", False)), bounds_mode=str(args.get("bounds_mode") or "WARN"),
                )["program"]
            except Exception as exc: return {"ok": False, "code": "invalid", "error": str(exc)}
        if name == "angelo_scene_program" and args.get("script") is not None:
            try:
                from angelo_agent import apvm_lite
                args = apvm_lite.compile_script_to_program(args["script"], base_args={k: v for k, v in args.items() if k != "script"})
            except Exception as exc: return {"ok": False, "code": "invalid", "error": str(exc)}
        if name == "angelo_scene_program" and isinstance(args.get("programs"), list):
            if args.get("operations") is not None: return {"ok": False, "code": "invalid", "error": "Specify either 'operations' or 'programs', not both"}
            programs = args["programs"]
            if not (1 <= len(programs) <= 6): return {"ok": False, "code": "invalid", "error": "programs must contain 1-6 sub-programs"}
            results = []
            for idx, sub in enumerate(programs):
                if not isinstance(sub, dict) or not isinstance(sub.get("operations"), list) or not sub["operations"]:
                    return {"ok": False, "code": "invalid", "error": f"programs[{idx}] requires non-empty operations"}
                sub_args = dict(sub); sub_args.setdefault("mode", args.get("mode", "APPLY"))
                if idx == len(programs) - 1 and args.get("post") is not None and "post" not in sub_args: sub_args["post"] = args["post"]
                step_res = self._maybe_session_lost(_srv("angelo_server_session_tool", {"session_id": sid, "tool": "angelo_scene_program", "arguments": sub_args}))
                if not step_res.get("ok"):
                    return {"ok": False, "batch": True, "completed": idx, "total": len(programs), "failed_index": idx,
                            "results": results, "failed_result": step_res, "error": step_res.get("error") or f"programs[{idx}] failed"}
                results.append(step_res)
            return {"ok": True, "batch": True, "completed": len(programs), "total": len(programs), "results": results}

        if name in ("angelo_query", "angelo_measure", "angelo_view", "angelo_scene_program", "angelo_job_start"):
            top_exports, job_dest, job_ow = [], None, False
            if name == "angelo_job_start":
                args.pop("file", None)
                raw_ow = args.get("overwrite", False)
                if not isinstance(raw_ow, bool): return {"ok": False, "code": "invalid", "error": "'overwrite' must be a boolean"}
                raw_th = args.get("attach_thumbnail", False)
                if not isinstance(raw_th, bool): return {"ok": False, "code": "invalid", "error": "'attach_thumbnail' must be a boolean"}
                job_ow = raw_ow
                if args.get("output"):
                    export_root = Path(source_file).expanduser().parent if source_file else (Path(work_dir) if work_dir else None)
                    if export_root is None:
                        return {"ok": False, "code": "invalid", "error": "No writable local workspace (set ANGELO_MCP_WORKDIR) to save rendered image"}
                    try:
                        job_dest = resolve_confined_output(export_root, args["output"], overwrite=job_ow)
                        _reject_private_path(job_dest)
                    except ValueError as err: return {"ok": False, "code": "invalid", "error": str(err)}
                    args["output"] = job_dest.relative_to(export_root.resolve()).as_posix()
            if name == "angelo_scene_program":
                for ek, efmt in (("export_glb", "GLB"), ("export_path", "AUTO")):
                    if ek in args and args.get(ek) is not None:
                        ev = str(args.pop(ek) or "").strip()
                        if not ev: return {"ok": False, "code": "invalid", "error": f"{ek} must be a non-empty output filename"}
                        top_exports.append({"output": ev, "format": efmt, "overwrite": True})
            res = self._maybe_session_lost(_srv("angelo_server_session_tool", {"session_id": sid, "tool": name, "arguments": args}))
            if name == "angelo_job_start" and job_dest is not None and isinstance(res, dict) and res.get("ok") is not False:
                dl_url = _extract_download_url(res)
                if dl_url:
                    dl = _srv("angelo_server_download", {"download_url": dl_url, "output_path": str(job_dest), "overwrite": job_ow})
                    if not dl.get("ok"): return dl
                    res = dict(res, local_output_path=dl.get("output_path"), local_bytes=dl.get("bytes"))
            if top_exports and isinstance(res, dict) and res.get("ok") is not False:
                exp_receipts = []
                for spec in top_exports:
                    er = self.call("angelo_export_file", spec, base_url, token=token, agent_token=agent_token, allow_insecure_http=allow_insecure_http)
                    if not isinstance(er, dict) or not er.get("ok"):
                        post = dict(res.get("post") or {"ok": True, "completed": []})
                        post.update(ok=False, failed_step="export", error=(er or {}).get("error") or "export failed")
                        res = dict(res, post=post); break
                    exp_receipts.append(er)
                else:
                    post = dict(res.get("post") or {"ok": True, "completed": []})
                    post["export"] = exp_receipts[0] if len(exp_receipts) == 1 else exp_receipts
                    post["completed"] = list(post.get("completed") or ()) + ["export"]
                    res = dict(res, post=post)
            if auto_meta and isinstance(res, dict) and res.get("ok") is not False:
                res = dict(res, session_opened=auto_meta)
            return res
        return {"ok": False, "error": f"Unsupported unified headless tool: {name}"}
