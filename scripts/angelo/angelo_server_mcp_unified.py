# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified 11-tool headless MCP adapter for ``scripts/angelo/angelo_server_mcp.py``.

Exposes the EXACT SAME canonical 11 ``angelo_*`` tool contract as desktop/local
``angelo_mcp.py --mode headless`` (``headless_mcp_contract.HEADLESS_TOOL_NAMES``) over an
``angelo-server`` HTTP endpoint, with safe save-back on close, confined downloads, and explicit
validation across macOS, Windows, and Linux.
"""

import os
from pathlib import Path
import sys
import threading

_ADDONS_CORE = Path(__file__).resolve().parents[1] / "addons_core"
_OPEN_ALLOWED_KEYS = frozenset({"file", "mode", "output", "in_place", "preview", "include_signatures", "studios", "profile"})
_WINDOWS_RESERVED = frozenset({
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *(f"COM{n}" for n in range(10)), *(f"LPT{n}" for n in range(10)),
})


def _load_contract():
    """Import ``headless_mcp_contract`` from the sibling Angelo tree when present, else standalone fallback."""
    if _ADDONS_CORE.is_dir():
        if str(_ADDONS_CORE) not in sys.path:
            sys.path.insert(0, str(_ADDONS_CORE))
        from angelo_agent import external_mcp_tools, headless_mcp_contract, studio_profiles, v330_tools_registry
        hd = external_mcp_tools.app_tools("headless")
        return {
            "tools": hd["tools"],
            "instructions": hd["instructions"],
            "names": headless_mcp_contract.HEADLESS_TOOL_SET,
            "core_card": headless_mcp_contract.build_core_signature_card,
            "attach_sigs": studio_profiles.attach_open_file_signatures,
            "compact_kinds": headless_mcp_contract.compact_kind_signatures,
            "catalog_exec": v330_tools_registry.execute_catalog_search,
            "catalog_validate": v330_tools_registry.validate_v330_tool,
        }
    names = (
        "angelo_open_file", "angelo_file_status", "angelo_close_file",
        "angelo_query", "angelo_measure", "angelo_view", "angelo_scene_program",
        "angelo_action_catalog_search", "angelo_job_start",
        "angelo_import_file", "angelo_export_file",
    )
    tools = [
        {"name": n, "description": f"Unified headless Angelo tool ({n}) over angelo-server.",
         "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True}}
        for n in names
    ]
    return {
        "tools": tools,
        "instructions": (
            "Angelo unified headless MCP bridge over angelo-server (11 canonical angelo_* tools). "
            "Angelo Studios beyond stock Blender: Anime/VRoid/VRM, 4-track Hair (stylized_hair_*, hair_*), "
            "Cloth/Garment, Unreal 5.9 (ANGELO_UNREAL; no Epic binaries), OpenPBR/CAD/Sim (FEATURES). "
            "Use angelo_action_catalog_search(scope='ACTION'|'TOOL'|'NODE_TYPE'|'FEATURE', family_index=true) to discover studios."
        ),
        "names": frozenset(names),
        "core_card": lambda: "",
        "compact_kinds": None,
        "catalog_exec": None,
        "catalog_validate": None,
    }


def _reject_symlink_ancestors(path, stop_at):
    """Refuse symlinks on ``path`` or any ancestor up to ``stop_at``."""
    cur = path
    root = stop_at.resolve()
    while True:
        if cur.is_symlink() or getattr(cur, "is_junction", lambda: False)():
            raise ValueError(f"Output path must not traverse or target a symlink: {path.name!r}")
        if cur == stop_at or cur.resolve() == root or cur == cur.parent:
            break
        cur = cur.parent


def resolve_confined_output(root_dir, raw_output, *, overwrite=False):
    """Confine a relative export/save-back path strictly inside ``root_dir`` with no traversal or symlinks."""
    text = str(raw_output or "").strip()
    if not text or "\0" in text:
        raise ValueError("Output path must be a non-empty relative path")
    norm = text.replace("\\", "/")
    if norm.startswith("/") or norm.startswith("//") or (len(norm) >= 2 and norm[1] == ":"):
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


def _choose_working_copy(source_path):
    """Pick a non-colliding working-copy ``.blend`` beside ``source_path`` (never overwrites source)."""
    parent, stem = source_path.parent, source_path.stem
    cand = parent / f"{stem}.angelo_work.blend"
    if not os.path.lexists(cand):
        return cand
    for idx in range(2, 1000):
        cand = parent / f"{stem}.angelo_work_{idx}.blend"
        if not os.path.lexists(cand):
            return cand
    raise ValueError(f"Could not allocate a unique working copy beside {source_path.name!r}")


class UnifiedServerBridge:
    """Stateful session binding translating the 11 canonical ``angelo_*`` tools to ``angelo-server`` HTTP."""

    def __init__(self, call_server_fn):
        self._call = call_server_fn
        self._lock = threading.Lock()
        self._opening = False
        self.session_id = None
        self.source_file = None
        self.save_target = None
        self.in_place = False
        self.created_new = False
        self.preview_url = None
        self._auto_default = False
        self._dirty = False
        self._contract = None

    def contract(self):
        if self._contract is None:
            self._contract = _load_contract()
        return self._contract

    def tools(self):
        return self.contract()["tools"]

    def instructions(self):
        return self.contract()["instructions"]

    def handles(self, name):
        return name in self.contract()["names"]

    def _active_state(self):
        with self._lock:
            return self.session_id, self.source_file, self.save_target, self.in_place, self.created_new

    def _open_file(self, args, _srv):
        extra = sorted(set(args) - _OPEN_ALLOWED_KEYS)
        if extra:
            return {"ok": False, "code": "invalid",
                    "error": f"angelo_open_file in unified server mode does not accept: {', '.join(extra)}"}
        mode = str(args.get("mode") or "background").strip().lower()
        if mode not in ("background", "auto"):
            return {"ok": False, "code": "not_available",
                    "error": f"mode={mode!r} is unavailable on angelo-server; use mode='background'."}
        raw_file = str(args.get("file") or "").strip()
        if not raw_file:
            return {"ok": False, "code": "invalid", "error": "angelo_open_file requires a local .blend file path"}
        in_place = args.get("in_place", False)
        if not isinstance(in_place, bool):
            return {"ok": False, "code": "invalid", "error": "'in_place' must be a boolean"}
        raw_out = args.get("output")
        if in_place and raw_out:
            return {"ok": False, "code": "invalid", "error": "Specify either in_place=true or output, not both"}
        source_p = Path(raw_file).expanduser()
        if source_p.suffix.lower() != ".blend":
            return {"ok": False, "code": "invalid", "error": "angelo_open_file requires a .blend file path"}
        created_new = not source_p.is_file()
        try:
            if in_place:
                save_target = source_p
            elif raw_out:
                out_p = Path(str(raw_out)).expanduser()
                if out_p.suffix.lower() != ".blend":
                    raise ValueError("output must end with .blend")
                save_target = out_p if out_p.is_absolute() else resolve_confined_output(source_p.parent, raw_out, overwrite=False)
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
                self.session_id = self.source_file = self.save_target = self.preview_url = None
                self.in_place = self.created_new = self._auto_default = self._dirty = False
            if self.session_id is not None or self._opening:
                return {"ok": False, "code": "busy",
                        "error": "A headless session is already open or opening; call angelo_close_file first."}
            self._opening = True
        try:
            if stale_auto_sid is not None:
                try:
                    _srv("angelo_server_session_close", {"session_id": stale_auto_sid, "keep_workspace": False})
                except Exception:  # noqa: BLE001
                    pass
            create_args = {"agent": False, "preview": bool(args.get("preview", False))}
            if not created_new:
                up = _srv("angelo_server_upload", {"file_path": str(source_p)})
                if not up.get("ok"):
                    return up
                create_args["upload_id"] = up.get("upload_id")
            created = _srv("angelo_server_session_create", create_args)
            if not created.get("ok"):
                return created
            sid = created.get("session_id")
            with self._lock:
                self.session_id = sid
                self.source_file = str(source_p)
                self.save_target = str(save_target)
                self.in_place = bool(in_place)
                self.created_new = created_new
                self.preview_url = created.get("preview_url")
                self._auto_default = False
                self._dirty = False
            out = {
                "ok": True, "mode": "background", "backend": "angelo-server",
                "session_id": sid, "file": str(source_p), "working_file": str(save_target),
                "in_place": bool(in_place), "alive": True,
            }
            if created_new:
                out["created_new"] = True
            if created.get("preview_url"):
                out["live_preview_url"] = created["preview_url"]
            if args.get("include_signatures", True) is not False or args.get("studios") or args.get("profile"):
                attach = self.contract().get("attach_sigs")
                if callable(attach):
                    try:
                        attach(out, args)
                    except ValueError as err:
                        return {"ok": False, "code": "invalid", "error": str(err)}
                elif args.get("include_signatures", True) is not False:
                    card = self.contract()["core_card"]()
                    if card:
                        out["action_signatures"] = card
            return out
        finally:
            with self._lock:
                self._opening = False

    def _close_file(self, _srv):
        sid, source_file, save_target, in_place, created_new = self._active_state()
        saved_to = None
        if save_target:
            target_p = Path(save_target)
            exp = _srv("angelo_server_session_export", {
                "session_id": sid, "export_format": "BLEND", "output_path": target_p.name,
            })
            if not exp.get("ok") or not exp.get("download_url"):
                return {
                    "ok": False, "code": "save_failed",
                    "error": (f"Refusing to discard remote session {sid}: failed to export .blend for save-back "
                              f"({exp.get('error') or 'no download_url'}). Session remains open."),
                }
            dl = _srv("angelo_server_download", {
                "download_url": exp["download_url"],
                "output_path": str(target_p),
                "overwrite": bool(in_place),
            })
            if not dl.get("ok"):
                return {
                    "ok": False, "code": "save_failed",
                    "error": (f"Refusing to close remote session {sid}: failed to write local save-back "
                              f"to {target_p}: {dl.get('error')}. Session remains open."),
                }
            saved_to = dl.get("output_path") or str(target_p)
        closed = _srv("angelo_server_session_close", {"session_id": sid, "keep_workspace": False})
        if not closed.get("ok"):
            return dict(closed, saved_to=saved_to)
        with self._lock:
            self.session_id = None
            self.source_file = None
            self.save_target = None
            self.in_place = False
            self.created_new = False
            self.preview_url = None
            self._auto_default = False
            self._dirty = False
        return {
            "ok": True, "closed": source_file, "saved_to": saved_to,
            "created_new": created_new, "session_id": sid,
            "mode": "background", "backend": "angelo-server",
        }

    def _auto_open_blank(self, _srv):
        """Auto-initialize a blank remote session when a scene/file tool runs before ``angelo_open_file``."""
        if str(os.environ.get("ANGELO_P1_ZERO_LIFECYCLE", "1")).strip().lower() in ("0", "false", "no", "off"):
            return None, None
        with self._lock:
            if self.session_id is not None or self._opening:
                return self.session_id, None
            self._opening = True
        try:
            created = _srv("angelo_server_session_create", {"agent": False, "preview": False})
            if not created.get("ok") or not created.get("session_id"):
                return None, created
            sid = created["session_id"]
            with self._lock:
                self.session_id = sid
                self.source_file = None
                self.save_target = None
                self.in_place = False
                self.created_new = True
                self.preview_url = created.get("preview_url")
                self._auto_default = True
                self._dirty = False
            return sid, {"auto_opened": True, "default_blank": True, "session_id": sid, "created_new": True}
        finally:
            with self._lock:
                self._opening = False

    def call(self, name, args, base_url, token="", *, agent_token="", allow_insecure_http=None):
        args = dict(args) if isinstance(args, dict) else {}

        def _srv(srv_tool, srv_args):
            return self._call(
                srv_tool, srv_args, base_url, token=token,
                agent_token=agent_token, allow_insecure_http=allow_insecure_http,
            )

        if name == "angelo_action_catalog_search":
            kinds = args.get("kinds")
            compact_fn = self.contract().get("compact_kinds")
            if isinstance(kinds, list) and kinds and callable(compact_fn):
                return compact_fn(kinds)
            scope = str(args.get("scope") or "ACTION").strip().upper()
            cat_exec = self.contract().get("catalog_exec")
            cat_val = self.contract().get("catalog_validate")
            if callable(cat_exec) and callable(cat_val) and scope != "NODE_TYPE":
                try:
                    validated = cat_val("angelo_action_catalog_search", args)
                except ValueError as err:
                    return {"ok": False, "code": "invalid", "error": str(err)}
                return cat_exec(validated)
            fwd = {"query": str(args.get("query") or ""), "limit": int(args.get("limit") or 6)}
            for key in ("queries", "scope", "family_index", "category", "compact", "include_schema"):
                if key in args and args[key] is not None:
                    fwd[key] = args[key]
            return _srv("angelo_server_catalog", fwd)

        if name == "angelo_open_file":
            return self._open_file(args, _srv)

        sid, source_file, save_target, _in_place, _created_new = self._active_state()
        auto_meta = None
        if sid is None and name not in ("angelo_file_status", "angelo_close_file"):
            sid, opened_meta = self._auto_open_blank(_srv)
            if sid is None:
                if isinstance(opened_meta, dict) and opened_meta.get("ok") is False:
                    return opened_meta
                return {"ok": False, "code": "no_file",
                        "error": "No headless session is open; call angelo_open_file first."}
            auto_meta = opened_meta
        if sid is None:
            return {"ok": False, "code": "no_file",
                    "error": "No headless session is open; call angelo_open_file first."}
        if name in ("angelo_scene_program", "angelo_import_file"):
            with self._lock:
                self._dirty = True

        if name == "angelo_file_status":
            st = _srv("angelo_server_session_manage", {"action": "status", "session_id": sid})
            if not st.get("ok"):
                return st
            return dict(st, mode="background", backend="angelo-server", file=source_file,
                        working_file=save_target, session_id=sid)

        if name == "angelo_close_file":
            return self._close_file(_srv)

        if name == "angelo_import_file":
            raw_file = str(args.get("file") or "").strip()
            if not raw_file:
                return {"ok": False, "error": "angelo_import_file requires file"}
            local_p = Path(raw_file).expanduser()
            import_path = raw_file
            if local_p.is_file():
                up = _srv("angelo_server_upload", {"file_path": str(local_p)})
                if not up.get("ok"):
                    return up
                import_path = up.get("path") or up.get("staged_path") or raw_file
            op_params = {"path": import_path}
            for k in ("format", "scale", "max_objects", "max_vertices"):
                if k in args and args[k] is not None:
                    op_params[k] = args[k]
            return _srv("angelo_server_session_tool", {
                "session_id": sid,
                "tool": "angelo_scene_program",
                "arguments": {"mode": "APPLY", "operations": [{"kind": "asset_import", "target": None, "parameters": op_params}]},
            })

        if name == "angelo_export_file":
            overwrite = bool(args.get("overwrite", False))
            dest = None
            if args.get("output") and source_file:
                try:
                    dest = resolve_confined_output(Path(source_file).expanduser().parent, args["output"], overwrite=overwrite)
                except ValueError as err:
                    return {"ok": False, "code": "invalid", "error": str(err)}
            exp_args = {"session_id": sid}
            if args.get("target"):
                exp_args["target"] = args["target"]
            if args.get("format"):
                exp_args["export_format"] = args["format"]
            if args.get("output"):
                exp_args["output_path"] = Path(str(args["output"])).name
            if args.get("selection_only"):
                exp_args["selection_only"] = True
            res = _srv("angelo_server_session_export", exp_args)
            if not res.get("ok"):
                return res
            dl_url = res.get("download_url")
            if dl_url and dest is not None:
                dl = _srv("angelo_server_download", {
                    "download_url": dl_url, "output_path": str(dest), "overwrite": overwrite,
                })
                if not dl.get("ok"):
                    return dl
                res = dict(res, local_output_path=dl.get("output_path"), local_bytes=dl.get("bytes"))
            return res

        if name == "angelo_scene_program" and args.get("zones") is not None:
            try:
                from angelo_agent import mars_mycelium
                base_args = {k: v for k, v in args.items() if k not in ("zones", "palette", "auto_ground_z", "bounds_mode", "max_workers")}
                mres = mars_mycelium.compile_spatial_zones(
                    args["zones"], palette=args.get("palette"),
                    max_workers=int(args.get("max_workers") or 4), base_args=base_args,
                    auto_ground_z=bool(args.get("auto_ground_z", False)),
                    bounds_mode=str(args.get("bounds_mode") or "WARN"),
                )
                args = mres["program"]
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "code": "invalid", "error": str(exc)}

        if name == "angelo_scene_program" and args.get("script") is not None:
            try:
                from angelo_agent import apvm_lite
                base_args = {k: v for k, v in args.items() if k != "script"}
                args = apvm_lite.compile_script_to_program(args["script"], base_args=base_args)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "code": "invalid", "error": str(exc)}

        if name == "angelo_scene_program" and isinstance(args.get("programs"), list):
            if args.get("operations") is not None:
                return {"ok": False, "code": "invalid", "error": "Specify either 'operations' or 'programs', not both"}
            programs = args["programs"]
            if not (1 <= len(programs) <= 6):
                return {"ok": False, "code": "invalid", "error": "programs must contain 1-6 sub-programs"}
            results = []
            for idx, sub in enumerate(programs):
                if not isinstance(sub, dict) or not isinstance(sub.get("operations"), list) or not sub["operations"]:
                    return {"ok": False, "code": "invalid", "error": f"programs[{idx}] requires non-empty operations"}
                sub_args = dict(sub)
                sub_args.setdefault("mode", args.get("mode", "APPLY"))
                if idx == len(programs) - 1 and args.get("post") is not None and "post" not in sub_args:
                    sub_args["post"] = args["post"]
                step_res = _srv("angelo_server_session_tool", {
                    "session_id": sid, "tool": "angelo_scene_program", "arguments": sub_args,
                })
                if not step_res.get("ok"):
                    return {"ok": False, "batch": True, "completed": idx, "total": len(programs),
                            "failed_index": idx, "results": results, "failed_result": step_res,
                            "error": step_res.get("error") or f"programs[{idx}] failed"}
                results.append(step_res)
            return {"ok": True, "batch": True, "completed": len(programs), "total": len(programs), "results": results}

        if name in ("angelo_query", "angelo_measure", "angelo_view", "angelo_scene_program", "angelo_job_start"):
            top_exports = []
            if name == "angelo_scene_program":
                for ek, efmt in (("export_glb", "GLB"), ("export_path", "AUTO")):
                    if ek in args and args.get(ek) is not None:
                        ev = str(args.pop(ek) or "").strip()
                        if not ev:
                            return {"ok": False, "code": "invalid", "error": f"{ek} must be a non-empty output filename"}
                        top_exports.append({"output": ev, "format": efmt, "overwrite": True})
            res = _srv("angelo_server_session_tool", {
                "session_id": sid, "tool": name, "arguments": args,
            })
            if top_exports and isinstance(res, dict) and res.get("ok") is not False:
                exp_receipts = []
                for spec in top_exports:
                    er = self.call("angelo_export_file", spec, base_url, token=token,
                                   agent_token=agent_token, allow_insecure_http=allow_insecure_http)
                    if not isinstance(er, dict) or not er.get("ok"):
                        post = dict(res.get("post") or {"ok": True, "completed": []})
                        post.update(ok=False, failed_step="export", error=(er or {}).get("error") or "export failed")
                        res = dict(res, post=post)
                        break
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
