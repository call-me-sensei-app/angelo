# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Source vetting, shadow controller, read execution, layout, thumbnail and checkpoint helpers for ``worker_host``."""

import base64
from collections import OrderedDict
import os
from pathlib import Path
import time
import uuid

from . import worker_refusals as refusals
from .worker_pictures import carry as _carry, pictures_in as _references


def shadow_class(ui):
    """``Controller`` that keeps the committed program's evidence (``capture_program``) for Angelo's completion."""
    from . import program_completion

    class ShadowController(ui.Controller):
        worker_shadow = True   # A worker chat's calls on the lanes: discovery lists only its set (parallel_access).

        def finish_tool(self, call, result, *, persist=True):
            captures = self.__dict__.setdefault("captures", {})
            if self.pending.get(call.id) is call and captures.get(call.id) is None:
                captures[call.id] = program_completion.capture_program(self.native_jobs.get(call.id))
            return super().finish_tool(call, result, persist=persist)
    return ShadowController


def bind_identifiers(host, shadow, request):
    """The chat's observed handles (``remote_executor._identifiers``); False when this worker lacks them."""
    from .identifiers import IdentifierTable
    digest = request.get("identifiers_digest")
    if "identifiers" in request:
        value = request["identifiers"]
        table = IdentifierTable.load(value, "worker") if value is not None else None
        if value is not None and table is None:
            error = ValueError("The chat's observed handles are not a valid table; nothing ran")
            error.partial_changes_possible = False
            raise error
        host.tables[shadow.state["id"]] = (digest, table)
    known = host.tables.get(shadow.state["id"])
    if known is None or known[0] != digest:
        return False
    shadow._identifiers = known[1]
    return True


def credit_reads(host, request):
    """Apply deferred recovery read credits acknowledged by the host."""
    credits = host.__dict__.setdefault("_deferred_credits", OrderedDict())
    applied = 0
    for token in request.get("tokens") or ():
        entry = credits.pop(token, None)
        if entry is not None:
            fn, nbytes = entry
            host._deferred_credit_bytes = max(0, getattr(host, "_deferred_credit_bytes", 0) - nbytes)
            if callable(fn):
                fn()
                applied += 1
    return {"credited": applied}


def execute_read(host, shadow, executor, request):
    """Run one non-edit tool in the worker, carrying view pictures and deferred recovery credits."""
    from .recovery_evidence import collect
    from .refusal_codes import RefusalError, error_result
    from .view_spec import TOOL_NAME as VIEW
    name = request.get("name")
    is_direct = bool(request.get("direct"))
    if refusals.draws(name):   # Drawn offscreen as the rail's picture is (the hosted path's views too).
        host.gpu(request)
        executor.observation_store = shadow.references
    with collect() as records:
        try:
            result = executor.execute(request["name"], request["arguments"])
        except RefusalError as error:
            if not is_direct:
                raise
            result = error_result(error, scene_changed=False)
    if not isinstance(result, dict):
        cancel_fn = getattr(result, "cancel", None) or getattr(result, "stop", None)
        if callable(cancel_fn):
            try:
                cancel_fn()
            except Exception:  # noqa: BLE001
                pass
        mgr, rec = getattr(result, "manager", None), getattr(result, "record", None)
        if mgr is not None and isinstance(rec, dict) and rec.get("id"):
            try:
                mgr.store.remove(rec["id"])
            except Exception:  # noqa: BLE001
                pass
        result = {
            "error": f"{name} returned an asynchronous pending handle in a background worker without a window loop",
            "error_code": "UNSUPPORTED",
            "scene_changed": False,
        }
    credit_token = None
    evicted_tokens = []
    if is_direct:
        barrier = getattr(shadow, "recovery_barrier", None)
        if barrier is not None and isinstance(result, dict):
            result, credit_fn = barrier.defer_read(
                name, records, result, require_complete_report=True,
            )
            if credit_fn is not None:
                credit_token = uuid.uuid4().hex
                credits = host.__dict__.setdefault("_deferred_credits", OrderedDict())
                # Drop stale tokens from older recovery epochs/generations before enforcing caps.
                live_token = (getattr(barrier, "_reset_epoch", 0), barrier.generation)
                for old_k in [k for k, (fn, _nb) in list(credits.items())
                              if getattr(fn, "captured_token", None) not in (None, live_token)]:
                    evicted_fn, evicted_nb = credits.pop(old_k)
                    host._deferred_credit_bytes = max(
                        0, getattr(host, "_deferred_credit_bytes", 0) - evicted_nb,
                    )
                    rel = getattr(evicted_fn, "release", None)
                    if callable(rel):
                        rel()
                entry_bytes = int(getattr(credit_fn, "retained_bytes", 0) or 0)
                credits[credit_token] = (credit_fn, entry_bytes)
                host._deferred_credit_bytes = getattr(host, "_deferred_credit_bytes", 0) + entry_bytes
                # Enforce both count (1024, matching CALLS_KEPT) and byte (4 MiB) bounds;
                # report evicted live tokens so the host expires matching pollable receipts in lockstep.
                while len(credits) > 1024 or host._deferred_credit_bytes > 4 * 1024 * 1024:
                    evicted_k, (evicted_fn, evicted_nb) = credits.popitem(last=False)
                    evicted_tokens.append(evicted_k)
                    host._deferred_credit_bytes = max(0, host._deferred_credit_bytes - evicted_nb)
                    rel = getattr(evicted_fn, "release", None)
                    if callable(rel):
                        rel()
    if name == VIEW and isinstance(result, dict) and not result.get("error"):
        _carry(result, shadow.references, prefer_jpeg=(is_direct and not bool(request.get("prefer_png"))))
    answer = {"result": result, "evidence": records, "gpu_verdict": [True, ""] if name == VIEW else None}
    if name == VIEW:
        try:
            from . import scene_settings
            if (win := host.ui.main_window()) and getattr(win, "scene", None) is not None:
                answer["scene_revision"] = scene_settings.settings_revision(win.scene)
        except Exception:  # noqa: BLE001
            pass
    if credit_token is not None:
        answer["recovery_credit_token"] = credit_token
    if evicted_tokens:
        answer["evicted_credit_tokens"] = evicted_tokens
    return answer


def layout(host):
    """What the saved part shows at its top level, for Angelo's live view (``live_layout``), or None when it
    cannot be read: the edit it follows already ran and saved, so it is never reported as failed for this, and
    a worker still starts (break-it P1-5 L2)."""
    from .live_layout import layout as build_layout
    from .worker_merge import view_state
    try:
        window = host.ui.main_window()
        with host.bpy.context.temp_override(window=window):
            depsgraph = host.bpy.context.evaluated_depsgraph_get()
        # The view layer's visibility too: a merge appends the part's data, never its view layer (worker_merge).
        object_count = sum(1 for obj in host.bpy.data.objects if obj.library is None and obj.users > 0)
        return dict(build_layout(window.scene, host.revision, depsgraph),
                    view=view_state(window.scene, window.view_layer),
                    object_count=object_count)
    except Exception as error:   # noqa: BLE001 - the live view waits for the next save instead.
        print("Angelo worker: layout:", type(error).__name__, error)
        return None


def vet_source(host, *, check_relative=False, source_dir=None, state_directory=None,
               reject_linked_libraries=False, private_roots=None, private_families=None):
    """Inspect the open document (loaded with ``--disable-autoexec``) for scripted Python drivers (including on
    embedded node trees and shape keys), auto-running text datablocks, unpacked external linked libraries/assets,
    and (optionally) unpacked relative ``//`` external dependencies.

    Every library and external asset path is validated in-worker against symlink/junction and private-root rules,
    so the IPC reply stays strictly bounded even on scenes with thousands of external dependencies.
    """
    from . import external_background
    from .worker_merge import embedded_holders
    bpy = host.bpy
    scripted_drivers, auto_texts, relative_paths = [], [], []
    linked_libraries = []
    symlink_libraries, private_libraries, unresolvable_libraries, relative_linked_libraries = [], [], [], []
    private_assets = []
    linked_library_count = 0
    external_path_count = 0
    seen_holders, pinned_holders = set(), []
    for prop in bpy.data.bl_rna.properties:
        if prop.type != "COLLECTION" or prop.identifier == "all_ids":
            continue
        collection = getattr(bpy.data, prop.identifier, None)
        if collection is None:
            continue
        for block in collection:
            for holder, suffix in embedded_holders(block, seen=seen_holders, pinned=pinned_holders):
                anim = getattr(holder, "animation_data", None)
                if anim is None:
                    continue
                for fc in getattr(anim, "drivers", ()):
                    drv = getattr(fc, "driver", None)
                    if drv is not None and getattr(drv, "type", None) == "SCRIPTED":
                        scripted_drivers.append(f"{prop.identifier}:{getattr(block, 'name', '?')}{suffix}")
                        break
                if len(scripted_drivers) >= 16:
                    break
            if len(scripted_drivers) >= 16:
                break
        if len(scripted_drivers) >= 16:
            break
    for text in getattr(bpy.data, "texts", ()):
        if getattr(text, "use_module", False):
            auto_texts.append(getattr(text, "name", "?"))
            if len(auto_texts) >= 16:
                break

    part_parent = Path(os.path.abspath(str(host.part))).parent
    base_dir = Path(os.path.abspath(str(source_dir))) if source_dir else part_parent
    extra_roots = tuple(private_roots or ())
    extra_families = tuple((pair[0], pair[1]) for pair in (private_families or ()) if len(pair) == 2)

    def _resolve_dep(raw_fp, owner_lib=None):
        """Resolve a Blender datablock path without double-rebasing indirect libraries.

        Blender's ``fix_relpaths_library()`` already rebases ``Library.filepath`` to the open
        ``.blend`` file, so library records pass ``owner_lib=None``; datablocks owned by a
        library pass ``owner_lib=block.library``.
        """
        try:
            abs_fp = str(bpy.path.abspath(raw_fp, library=owner_lib))
        except Exception:  # noqa: BLE001
            abs_fp = ""
        if abs_fp:
            cand = Path(abs_fp)
            if cand.is_absolute():
                return cand, abs_fp
        if not raw_fp:
            return None, ""
        if raw_fp.startswith("//"):
            cand = base_dir / raw_fp[2:]
            return cand, str(cand)
        cand = Path(raw_fp)
        if cand.is_absolute():
            return cand, str(cand)
        resolved = Path(os.path.abspath(str(base_dir / raw_fp)))
        return resolved, str(resolved)

    def _is_private(candidate):
        return external_background._is_private_path(
            candidate, state_directory=state_directory,
            extra_roots=extra_roots, extra_families=extra_families,
        )

    # Validate 100% of unpacked external libraries in-worker, keeping reported samples bounded to 16.
    for lib in getattr(bpy.data, "libraries", ()):
        if getattr(lib, "packed_file", None) is not None or getattr(lib, "is_archive", False):
            continue
        fp = str(getattr(lib, "filepath", "") or "")
        name = getattr(lib, "name", "?")
        linked_library_count += 1
        resolved, abs_str = _resolve_dep(fp, owner_lib=None)
        if len(linked_libraries) < 16:
            linked_libraries.append({"name": name, "filepath": fp, "abspath": abs_str})
        if not fp:
            continue
        if check_relative and fp.startswith("//"):
            if len(relative_linked_libraries) < 16:
                relative_linked_libraries.append(name)
            if len(relative_paths) < 16:
                relative_paths.append(f"libraries:{name}")
        if resolved is None or not resolved.is_absolute():
            if len(unresolvable_libraries) < 16:
                unresolvable_libraries.append(name)
            continue
        try:
            external_background.check_no_link_ancestors(resolved, include_leaf=True, label="linked library")
        except ValueError:
            if len(symlink_libraries) < 16:
                symlink_libraries.append(name)
        if _is_private(resolved) and len(private_libraries) < 16:
            private_libraries.append(name)

    def _check_asset(kind, name, fp, owner_lib):
        nonlocal external_path_count
        if not isinstance(fp, str) or not fp:
            return
        external_path_count += 1
        resolved, _abs_str = _resolve_dep(fp, owner_lib=owner_lib)
        if resolved is not None and resolved.is_absolute() and _is_private(resolved):
            if len(private_assets) < 16:
                private_assets.append(f"{kind}:{name}")
        if check_relative and fp.startswith("//") and len(relative_paths) < 16:
            relative_paths.append(f"{kind}:{name}")

    # Validate 100% of unpacked external assets in-worker without sending unbounded lists over IPC.
    for kind in ("images", "sounds", "fonts", "volumes", "movieclips", "cache_files"):
        for block in getattr(bpy.data, kind, ()):
            if (getattr(block, "packed_file", None) is not None
                    or bool(getattr(block, "packed_files", None))
                    or getattr(block, "is_archive", False)):
                continue
            _check_asset(kind, getattr(block, "name", "?"),
                         getattr(block, "filepath", "") or "", getattr(block, "library", None))
    for scene in getattr(bpy.data, "scenes", ()):
        seq = getattr(scene, "sequence_editor", None)
        strips = getattr(seq, "strips_all", None) or getattr(seq, "sequences_all", None) or ()
        scene_lib = getattr(scene, "library", None)
        for strip in strips:
            strip_name = getattr(strip, "name", "?")
            for attr in ("filepath", "directory"):
                _check_asset("sequencer", strip_name, getattr(strip, attr, "") or "", scene_lib)
            sound = getattr(strip, "sound", None)
            if sound is not None and getattr(sound, "packed_file", None) is None:
                _check_asset("sequencer_sound", strip_name,
                             getattr(sound, "filepath", "") or "", getattr(sound, "library", None))

    ok = not (
        scripted_drivers
        or auto_texts
        or relative_paths
        or symlink_libraries
        or private_libraries
        or unresolvable_libraries
        or relative_linked_libraries
        or private_assets
        or (reject_linked_libraries and linked_library_count > 0)
    )
    return {
        "ok": ok,
        "vetted_in_worker": True,
        "scripted_drivers": scripted_drivers,
        "auto_texts": auto_texts,
        "relative_paths": relative_paths,
        "linked_libraries": linked_libraries,
        "linked_library_count": linked_library_count,
        "external_path_count": external_path_count,
        "symlink_libraries": symlink_libraries,
        "private_libraries": private_libraries,
        "unresolvable_libraries": unresolvable_libraries,
        "relative_linked_libraries": relative_linked_libraries,
        "private_assets": private_assets,
    }


def thumbnail(host, shadow, executor, request):
    """A picture of the part as it is now, for Angelo's session rail: ``angelo_view``'s own offscreen viewport
    draw (the same code the model's views use), never a render. PNG bytes, and how long the draw took."""
    from .view_spec import RESOLUTIONS
    size = request.get("size") if request.get("size") in RESOLUTIONS else RESOLUTIONS[0]
    shading = request.get("shading") if request.get("shading") in ("SOLID", "MATERIAL") else "SOLID"
    scene = host.ui.main_window().scene
    if not any(obj.visible_get() for obj in scene.objects):   # An empty part has no picture yet: nothing to frame.
        return {"pictures": [], "draw_ms": 0.0, "size": size, "shading": shading, "empty": True}
    host.gpu(request)
    executor.observation_store = shadow.references
    if request.get("fresh"):   # Measure a real draw: an unchanged scene is otherwise answered from view_cache.
        from . import view_cache
        view_cache.clear()
    started = time.perf_counter()
    result = executor.execute("angelo_view", {"views": ["ISO"], "shading": shading, "resolution": size})
    seconds = time.perf_counter() - started
    pictures = []
    for reference in _references(result):
        with open(reference["path"], "rb") as stream:
            pictures.append(base64.b64encode(stream.read()).decode("ascii"))
        shadow.references.discard_observation(reference)
    answer = {"pictures": pictures, "draw_ms": round(seconds * 1000, 3), "size": size, "shading": shading,
              "gpu_verdict": [True, ""]}
    if host.__dict__.pop("probe_ms", None) is not None:   # Once: what this worker's first picture spent on it.
        answer["probe_ms"] = host.__dict__.get("last_probe_ms")
    return answer


def checkpoint(host, request):
    """A request snapshot of this document into Angelo's store for the chat (``remote_executor``)."""
    from . import native_programs
    from .checkpoints import CheckpointStore
    from .document_checkpoint import capture
    staging = getattr(native_programs, "runtime_is_staging", native_programs.has_active_programs)
    if staging():
        raise RuntimeError("A program is still staging in the worker; its stage cannot be in a snapshot")
    store = CheckpointStore(request["root"], request["session"])
    return capture(host.bpy, store, host.ui.main_window(), host.part, capture_mode=request["capture_mode"],
                   purpose=request.get("purpose", "request"))
