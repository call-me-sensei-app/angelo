# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Part worker lifecycle and concurrent direct-tool dispatch mixin for ``external_parts.PartChannels``.

No ``bpy`` at import.
"""

from collections import OrderedDict
import os
import threading
from pathlib import Path

from . import external_background, owned_paths
from .external_parts_fs import (
    _allocate_part_dir,
    _part_owner_alive,
    _remove_part_dir,
    _slug,
    _validate_source_blend,
)


class _PartOpsMixin:
    """Mixed into ``PartChannels``: stale-dir sweep, open/list/close/stop, and off-thread part calls."""

    def sweep_stale_parts(self):
        """Remove leftover ``<state>/parallel/external/`` directories whose owning Angelo PID is no longer live.
        Called only AFTER claiming the endpoint so a second instance never touches the active instance's parts."""
        try:
            root = Path(self.env.state_directory()) / "parallel" / "external"
        except Exception:  # noqa: BLE001
            return
        if not root.is_dir():
            return
        live_dirs = set()
        with self._plock():
            for bucket in self._parts.values():
                for rec in bucket["items"].values():
                    if rec.get("dir") is not None:
                        live_dirs.add(os.fspath(rec["dir"]))
        try:
            for app_dir in list(root.iterdir()):
                if app_dir.is_dir() and not app_dir.is_symlink():
                    for child in list(app_dir.iterdir()):
                        if (child.is_dir() and not child.is_symlink()
                                and os.fspath(child) not in live_dirs
                                and not _part_owner_alive(child)):
                            _remove_part_dir(child)
        except OSError:
            pass

    def _part_open(self, work, arguments, *, key, digest, wait):
        label = work.client.label
        name = arguments.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 64 or any(ord(c) < 32 for c in name):
            return self._reply(work, None, "invalid", "name must be 1-64 printable characters")
        name = name.strip()

        controller = self.conversation(label, create=True)
        self._owned.setdefault(label, set()).add(controller.state["id"])
        refused = self._part_edit_refusal(controller, "open parallel parts")
        if refused is not None:
            return self._reply(work, controller, "refused", refused)

        source = None
        if "source_file" in arguments and arguments["source_file"] is not None:
            try:
                source = _validate_source_blend(
                    arguments["source_file"],
                    state_directory=self.env.state_directory(),
                    environ=self.environ,
                )
            except ValueError as error:
                return self._reply(work, controller, "invalid", str(error))

        limit = self._part_limit()
        if limit <= 0:
            return self._reply(work, controller, "refused",
                               "Parallel part workers are disabled in Angelo (worker limit is 0)")

        with self._plock():
            occupied = self._occupied_workers_locked()
            if occupied >= limit:
                return self._reply(
                    work, controller, "busy",
                    f"At most {limit} parallel worker(s) may be open at once ({occupied} in use); close a finished "
                    "part with angelo_part_close",
                )
            bucket = self._app_parts_locked(label)
            number = self._next_part_number_locked(label)
            part_id = f"p{number}"
            try:
                root = self._part_root(label)
                part_dir = _allocate_part_dir(root, f"p{number}-{_slug(name)}-")
            except OSError as error:
                return self._reply(work, controller, "unavailable",
                                   f"Could not allocate private part directory: {error.strerror or error}")
            part_path = part_dir / "part.blend"
            client = self._part_client_factory()(part_path)
            rec = {
                "part": part_id,
                "number": number,
                "name": name,
                "dir": part_dir,
                "path": part_path,
                "client": client,
                "state": "starting",
                "in_flight": 0,
                "merged": False,
                "credit_keys": {},
                "evicted_credits": OrderedDict(),
                "from_source": source is not None,
                "document_key": self.env.document_key(),
                "error": None,
            }
            bucket["items"][part_id] = rec

        record = self._make_part_record(work, key, digest, tool="angelo_part_open", part_id=part_id)
        doc_digest = self._snapshot.get("document")
        roots = tuple(self.env.private_roots())
        state_dir = self.env.state_directory()
        env_copy = dict(self.environ)

        def _expire_evicted_credits(tokens):
            to_evict = []
            with self._plock():
                evicted_set = rec["evicted_credits"]
                for tok in tokens:
                    evicted_set[tok] = None
                    while len(evicted_set) > 1024:
                        evicted_set.popitem(last=False)
                    ev_key = rec["credit_keys"].pop(tok, None)
                    if ev_key is not None:
                        to_evict.append(ev_key)
            for ev_key in to_evict:
                self._evict_key(ev_key)

        if hasattr(client, "on_credits_evicted"):
            client.on_credits_evicted = _expire_evicted_credits

        def start_worker():
            try:
                if source is not None:
                    owned_paths.require_writable(part_path)
                    external_background.copy_blend_exclusive(
                        source, part_path, mode=0o600, check_target_private=False,
                        label="source_file", state_directory=state_dir, environ=env_copy,
                    )
                with self._plock():
                    aborted = rec["state"] != "starting"
                if aborted:
                    client.stop(save_dirty=False)
                    _remove_part_dir(part_dir)
                    self._complete_part_record(
                        record, "unavailable", f"Parallel part {part_id} was closed before it finished starting",
                        result={"part": part_id, "name": name}, doc_digest=doc_digest, roots=roots,
                    )
                    return
                client.start()
                if source is not None:
                    vet_fn = getattr(client, "vet_source", None)
                    if vet_fn is not None:
                        proots, pfamilies = external_background._private_root_snapshot(
                            state_directory=state_dir, environ=env_copy,
                        )
                        if external_background._accepts_kwarg(vet_fn, "private_roots"):
                            vet = vet_fn(
                                check_relative=True,
                                source_dir=source.parent,
                                state_directory=state_dir,
                                reject_linked_libraries=True,
                                private_roots=proots,
                                private_families=pfamilies,
                            )
                        else:
                            vet = vet_fn(check_relative=True)
                        if not isinstance(vet, dict):
                            raise RuntimeError("source_file vetting returned an unexpected response")
                        reasons = []
                        if vet.get("scripted_drivers"):
                            reasons.append("scripted Python drivers (" + ", ".join(vet["scripted_drivers"][:4]) + ")")
                        if vet.get("auto_texts"):
                            reasons.append("auto-run text scripts (" + ", ".join(vet["auto_texts"][:4]) + ")")
                        if vet.get("linked_libraries") or vet.get("linked_library_count", 0) > 0:
                            libs = [item.get("name", "?") if isinstance(item, dict) else str(item)
                                    for item in (vet.get("linked_libraries") or ())[:4]]
                            reasons.append("external linked libraries" + (f" ({', '.join(libs)})" if libs else ""))
                        if vet.get("private_libraries") or vet.get("private_assets"):
                            reasons.append("external references inside Angelo's private state folders")
                        if vet.get("symlink_libraries"):
                            reasons.append("symbolic links in linked libraries")
                        if vet.get("relative_paths"):
                            reasons.append("unpacked relative '//' assets (" + ", ".join(vet["relative_paths"][:4]) + ")")
                        if reasons or not vet.get("ok", False):
                            detail = "; ".join(reasons) if reasons else "unsafe content"
                            raise ValueError("source_file refused: contains " + detail)
            except ValueError as error:
                with self._plock():
                    rec["state"] = "failed"
                    rec["error"] = str(error)
                    bucket["items"].pop(part_id, None)
                client.stop(save_dirty=False)
                _remove_part_dir(part_dir)
                self._complete_part_record(
                    record, "refused", str(error),
                    result={"part": part_id, "name": name, "error": str(error)},
                    doc_digest=doc_digest, roots=roots,
                )
                return
            except Exception as error:  # noqa: BLE001
                with self._plock():
                    rec["state"] = "failed"
                    rec["error"] = str(error)
                    bucket["items"].pop(part_id, None)
                client.stop(save_dirty=False)
                _remove_part_dir(part_dir)
                self._complete_part_record(
                    record, "unavailable", f"Parallel part {part_id} could not start: {error}",
                    result={"part": part_id, "name": name, "error": str(error)},
                    doc_digest=doc_digest, roots=roots,
                )
                return

            with self._plock():
                if rec["state"] != "starting":
                    bucket["items"].pop(part_id, None)
                    aborted = True
                else:
                    rec["state"] = "ready"
                    aborted = False
            if aborted:
                client.stop(save_dirty=False)
                _remove_part_dir(part_dir)
                self._complete_part_record(
                    record, "unavailable", f"Parallel part {part_id} was closed while starting",
                    result={"part": part_id, "name": name}, doc_digest=doc_digest, roots=roots,
                )
                return
            self._complete_part_record(
                record, "ok", f"Opened parallel part {part_id} ({name})",
                result=self._part_summary(part_id, rec), doc_digest=doc_digest, roots=roots,
            )

        self._park_or_reply(work, record, wait)
        threading.Thread(target=start_worker, daemon=True, name=f"AngeloPartOpen-{part_id}").start()

    def _part_list(self, work, *, key, digest):
        label = work.client.label
        controller = self.conversation(label, create=False)
        rows = []
        with self._plock():
            bucket = self._app_parts_locked(label)
            for part_id, rec in list(bucket["items"].items()):
                if rec["state"] == "ready" and not rec["client"].alive():
                    rec["state"] = "ended"
                rows.append(self._part_summary(part_id, rec, controller))
        record = self._make_part_record(work, key, digest, tool="angelo_part_list")
        self._complete_part_record(
            record, "ok", f"{len(rows)} parallel part(s)",
            result={"parts": rows, "limit": self._part_limit()}, controller=controller,
        )
        work.complete(dict(record["response"]))

    def _stop_part_record(self, rec):
        with self._plock():
            rec["state"] = "closed"
        client = rec["client"]
        part_dir = rec["dir"]

        def finish():
            try:
                client.stop(save_dirty=False)
            finally:
                _remove_part_dir(part_dir)

        thread = threading.Thread(target=finish, daemon=True, name=f"AngeloPartClose-{rec['part']}")
        stops = getattr(self, "_part_stop_threads", None)
        if stops is None:
            stops = self._part_stop_threads = []
        stops[:] = [t for t in stops if t.is_alive()]
        stops.append(thread)
        thread.start()

    def _part_close(self, work, arguments, *, key, digest):
        label = work.client.label
        part_id = arguments.get("part")
        if not isinstance(part_id, str) or not part_id:
            return self._reply(work, None, "invalid", "part must be a part id or 'all'")
        with self._plock():
            bucket = self._app_parts_locked(label)
            if part_id == "all":
                merging = [pid for pid, rec in bucket["items"].items() if rec["state"] == "merging"]
                if merging:
                    return self._reply(work, None, "busy",
                                       f"Cannot close parts while merge is in progress ({', '.join(merging)})")
                closed = list(bucket["items"].keys())
                recs = list(bucket["items"].values())
                bucket["items"].clear()
            else:
                rec = bucket["items"].get(part_id)
                if rec is None:
                    return self._reply(work, None, "invalid", f"No open parallel part named {part_id!r}")
                if rec["state"] == "merging":
                    return self._reply(work, None, "busy",
                                       f"Cannot close parallel part {part_id!r} while a merge is in progress")
                bucket["items"].pop(part_id, None)
                closed, recs = part_id, [rec]
        for rec in recs:
            self._stop_part_record(rec)
        record = self._make_part_record(work, key, digest, tool="angelo_part_close",
                                        part_id=part_id if part_id != "all" else None)
        msg = (f"Closed {len(closed)} parallel part(s)" if isinstance(closed, list)
               else f"Closed parallel part {closed}")
        self._complete_part_record(record, "ok", msg, result={"closed": closed})
        work.complete(dict(record["response"]))

    def _part_direct(self, work, part_id, tool, arguments, *, key, digest, wait):
        """Dispatch one direct tool call to a part worker off the main thread (concurrent across parts!)."""
        label = work.client.label
        doc_key = self.env.document_key()
        reads, _edits = external_background.background_tools()
        is_read = tool in reads

        if not is_read:
            controller = self.conversation(label, create=True)
            self._owned.setdefault(label, set()).add(controller.state["id"])
            refused = self._part_edit_refusal(controller, f"run {tool} in parallel part {part_id}")
            if refused is not None:
                return self._reply(work, controller, "refused", refused)

        with self._plock():
            rec = self._app_parts_locked(label)["items"].get(part_id)
            if rec is None:
                return self._reply(work, None, "invalid",
                                   f"No open parallel part named {part_id!r}; call angelo_part_list")
            if rec["document_key"] != doc_key:
                return self._reply(work, None, "stale",
                                   f"Parallel part {part_id} was opened for an earlier document; close it and open "
                                   "a new part for the current scene")
            if rec["state"] == "starting":
                return self._reply(work, None, "busy", f"Parallel part {part_id} is still starting; retry shortly")
            if rec["state"] == "merging":
                return self._reply(work, None, "busy", f"Parallel part {part_id} is currently being merged")
            if rec["state"] != "ready" or not rec["client"].alive():
                rec["state"] = "ended"
                return self._reply(work, None, "unavailable", f"Parallel part {part_id} is no longer running")
            rec["in_flight"] += 1

        record = self._make_part_record(work, key, digest, tool=tool, part_id=part_id)
        doc_digest = self._snapshot.get("document")
        roots = tuple(self.env.private_roots())

        def run_in_part():
            deliver_hooks = []
            try:
                call_fn = rec["client"].call
                call_kwargs = {}
                if external_background._accepts_kwarg(call_fn, "deliver_out"):
                    call_kwargs["deliver_out"] = deliver_hooks
                if not is_read and external_background._accepts_kwarg(call_fn, "defer_save"):
                    call_kwargs["defer_save"] = True   # Flushed concurrently by prepare_saves() before merge.
                code, message, result = call_fn(tool, arguments, **call_kwargs)
            except Exception as error:  # noqa: BLE001
                code, message, result = "unavailable", str(error), {"tool": tool, "error": str(error)}
            finally:
                with self._plock():
                    rec["in_flight"] = max(0, rec["in_flight"] - 1)
                    closed = rec["state"] == "closed"
            if closed:
                self._complete_part_record(
                    record, "unavailable", f"Parallel part {part_id} was closed before {tool} finished",
                    result={"part": part_id, "tool": tool}, doc_digest=doc_digest, roots=roots,
                )
                return
            if isinstance(result, dict):
                result["part"] = part_id
            promote = deliver_hooks[0] if deliver_hooks else None
            credit_tok = getattr(promote, "credit_token", None) if promote is not None else None
            if isinstance(credit_tok, str) and credit_tok:
                orig_promote = promote

                def _forget_token(tok=credit_tok):
                    with self._plock():
                        rec.get("credit_keys", {}).pop(tok, None)

                def promote_and_forget(fn=orig_promote, forget=_forget_token, rec_ref=record):
                    with self._dlock():
                        rec_ref["credit_consumed"] = True
                    forget()
                    fn()

                promote = promote_and_forget
                with self._dlock():
                    record["on_evict"] = _forget_token
            self._complete_part_record(
                record, code, message, result=result, doc_digest=doc_digest, roots=roots, promote=promote,
            )
            if isinstance(credit_tok, str) and credit_tok:
                already_evicted = False
                with self._plock():
                    if credit_tok in rec.get("evicted_credits", ()):
                        already_evicted = True
                    else:
                        with self._dlock():
                            still_live = self._direct_calls.get(key) is record and not record.get("credit_consumed")
                        if still_live:
                            rec.setdefault("credit_keys", {})[credit_tok] = key
                if already_evicted:
                    self._evict_key(key)

        self._park_or_reply(work, record, wait)
        threading.Thread(target=run_in_part, daemon=True, name=f"AngeloPartCall-{part_id}").start()
