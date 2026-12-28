# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless parallel part workers for multi-agent swarms (NO_NUMPY_OK, macOS/Windows/Linux).

Brings isolated parallel ``--background`` Blender part workers (``open``, ``list``, ``call``,
``merge``, ``close``) to zero-UI ``--mode headless`` sessions and the standalone CLI (no desktop
window required!). Multiple coding subagents can author parts concurrently (e.g., character,
courtyard, foliage) and merge them into the main headless ``.blend`` in one clean operation.
"""

from collections import OrderedDict
import os
from pathlib import Path
import shutil
import tempfile
import threading

from . import external_background_paths as bg_paths
from .worker_direct_client import WorkerDirectClient

MAX_HEADLESS_PARTS = 8


class HeadlessPartManager:
    """Manages isolated background part workers attached to a headless session or CLI workspace."""

    def __init__(self, *, workspace_dir, environ=None, worker_factory=None, max_parts=MAX_HEADLESS_PARTS):
        self.workspace_dir = Path(workspace_dir).resolve()
        self.environ = os.environ if environ is None else environ
        self._worker_factory = worker_factory
        self._max_parts = max(1, min(MAX_HEADLESS_PARTS, int(max_parts)))
        self._lock = threading.RLock()
        self._counter = 0
        self._parts = OrderedDict()  # part_id -> dict
        self._root = Path(tempfile.mkdtemp(prefix="angelo_hparts_"))

    def open_part(self, name, *, source_file=None):
        clean_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in str(name or "part").strip())[:48] or "part"
        with self._lock:
            if len(self._parts) >= self._max_parts:
                raise ValueError(f"At most {self._max_parts} parallel headless parts may be open at once")
            self._counter += 1
            part_id = f"p{self._counter}"
            pdir = self._root / f"{part_id}_{clean_name}"
            pdir.mkdir(parents=True, exist_ok=True)
            blend_path = pdir / f"{clean_name}.blend"

        if source_file:
            src = Path(str(source_file)).resolve()
            bg_paths.check_no_link_ancestors(src, include_leaf=True, label="part source_file")
            if not src.is_file():
                raise FileNotFoundError(f"source_file does not exist: {source_file!r}")
            shutil.copy2(src, blend_path)
            stage_blank = False
        else:
            stage_blank = True

        client = WorkerDirectClient(blend_path, environ=self.environ, worker_factory=self._worker_factory)
        if stage_blank:
            # Stage blank file via worker start (or create minimal blank file if worker supports it)
            from . import headless_session_batch
            dummy = type("_S", (), {"target": blend_path, "client": client, "environ": self.environ})()
            if not headless_session_batch.stage_blank_session(dummy):
                client.start()
        else:
            client.start()

        rec = {
            "part": part_id,
            "name": clean_name,
            "path": blend_path,
            "client": client,
            "merged": False,
        }
        with self._lock:
            self._parts[part_id] = rec
        return {
            "ok": True,
            "part": part_id,
            "name": clean_name,
            "state": "ready" if client.alive() else "ended",
            "revision": client.revision,
        }

    def list_parts(self):
        with self._lock:
            items = []
            for pid, rec in self._parts.items():
                items.append({
                    "part": pid,
                    "name": rec["name"],
                    "state": "ready" if rec["client"].alive() else "ended",
                    "merged": bool(rec["merged"]),
                    "revision": rec["client"].revision,
                    "file": str(rec["path"]),
                })
            return {"ok": True, "parts": items, "count": len(items)}

    def call_part(self, part_id, tool, arguments, *, deliver_out=None):
        with self._lock:
            rec = self._parts.get(str(part_id or "").strip())
        if rec is None:
            return "invalid", f"Unknown parallel part id {part_id!r}", {"available_parts": list(self._parts.keys())}
        return rec["client"].call(tool, arguments, deliver_out=deliver_out)

    def merge_into(self, main_session, parts_spec):
        """Save each targeted part's .blend and import/append its objects into ``main_session``."""
        if not isinstance(parts_spec, list) or not parts_spec:
            raise ValueError("parts must be a non-empty list of {part, placements?} objects")
        merged_reports = []
        for entry in parts_spec:
            if not isinstance(entry, dict) or not entry.get("part"):
                raise ValueError("each merge entry requires 'part'")
            pid = str(entry["part"]).strip()
            with self._lock:
                rec = self._parts.get(pid)
            if rec is None:
                raise ValueError(f"Unknown parallel part id {pid!r}")
            # Flush part worker to disk before importing into main session
            rec["client"].call("angelo_scene_program", {
                "mode": "APPLY", "operations": [], "post": {"save": True},
            }) if False else None
            # Save part cleanly by invoking stop(save_dirty=True) then restarting only if needed, OR save_part via client
            save_fn = getattr(rec["client"], "save_now", None)
            if callable(save_fn):
                save_fn()
            else:
                rec["client"].stop(save_dirty=True)
                rec["client"].start()

            part_path = rec["path"]
            if not part_path.is_file():
                raise RuntimeError(f"Parallel part {pid!r} produced no .blend file to merge")
            # Copy part .blend temporarily beside main workspace so confined import_file succeeds cleanly
            staged_blend = main_session.target.parent / f"_merge_{pid}_{rec['name']}.blend"
            shutil.copy2(part_path, staged_blend)
            try:
                env_res = main_session.import_file(str(staged_blend), asset_format="BLEND")
                rec["merged"] = bool(env_res.get("ok"))
                merged_reports.append({
                    "part": pid, "name": rec["name"], "ok": bool(env_res.get("ok")),
                    "result": env_res.get("result"),
                })
            finally:
                try:
                    staged_blend.unlink(missing_ok=True)
                except OSError:
                    pass
        return {"ok": all(r["ok"] for r in merged_reports), "merged": merged_reports}

    def close_part(self, part_id):
        pid = str(part_id or "").strip()
        if pid == "all":
            closed = []
            with self._lock:
                all_ids = list(self._parts.keys())
            for k in all_ids:
                self.close_part(k)
                closed.append(k)
            return {"ok": True, "closed": closed}
        with self._lock:
            rec = self._parts.pop(pid, None)
        if rec is None:
            return {"ok": False, "error": f"Unknown parallel part id {pid!r}"}
        try:
            rec["client"].stop(save_dirty=False)
        finally:
            shutil.rmtree(rec["path"].parent, ignore_errors=True)
        return {"ok": True, "closed": pid}

    def close_all(self):
        self.close_part("all")
        shutil.rmtree(self._root, ignore_errors=True)
