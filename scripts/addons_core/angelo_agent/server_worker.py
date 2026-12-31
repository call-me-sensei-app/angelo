# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Background job worker host for ``angelo-server`` inside ``Angelo --background``."""

import argparse
import os
from pathlib import Path
import queue
import stat
import sys
import threading

from . import external_cli_protocol, headless_preferences, owned_paths, protocol, v300_path_guard
from .server_worker_ops import (
    ensure_cycles_enabled as _ensure_cycles_enabled,
    export_scene_file as _export_scene_file,
    import_glb_meshes as _import_glb_meshes,
    load_input_blend_if_any as _load_input_blend_if_any,
    op_batch_rig_export as _op_batch_rig_export,
    op_blockout_render as _op_blockout_render,
    op_cloth_sim as _op_cloth_sim,
    op_mesh_to_hair as _op_mesh_to_hair,
    op_scene_program as _op_scene_program,
)
from .server_worker_session import (
    OBSERVATION_SESSION_ID,
    confine_input_path,
    confine_output_path,
    first_live_window,
    is_within as _is_within,
    op_session_export,
    op_session_load,
    op_session_preview_export,
    op_session_save,
    op_session_tool,
    session_state_snapshot,
    vet_glb_file,
    vet_opened_blend,
)


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="angelo-server-worker")
    parser.add_argument("--channel", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--private", required=True)
    parser.add_argument("--allow-input-root", action="append", default=[])
    parser.add_argument("--stateful", action="store_true", default=False)
    return parser.parse_args(argv)


def _ensure_private_dir(private_arg, environ):
    state = environ.get("ANGELO_STATE_DIR")
    if not state or environ.get("ANGELO_HEADLESS") != "1":
        raise RuntimeError("angelo-server worker runs only under headless server pool control")
    private = Path(private_arg)
    info = os.lstat(private)
    owner_only = sys.platform == "win32" or (info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700)
    if not stat.S_ISDIR(info.st_mode) or not owner_only or Path(state) != private / "state":
        raise RuntimeError("Worker private directory failed ownership/isolation check")
    return private


def _clear_module_caches():
    errors = []
    for mod_name, fn_name in (
        ("scene_checkpoint_ops", "clear_all_checkpoints"),
        ("pro_dcc_anim_ops", "clear_pose_library"),
        ("playback_cache_live", "reset_playback_cache_state"),
        ("neural_deformer_export", "reset_neural_hook_state"),
    ):
        mod = sys.modules.get(f"{__package__}.{mod_name}")
        if mod is None:
            continue
        fn = getattr(mod, fn_name, None)
        if callable(fn):
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{mod_name}.{fn_name}: {exc}")
    if errors:
        raise RuntimeError("Worker cache cleanup failed: " + "; ".join(errors))


def _read_effective_budget(bpy):
    prefs = getattr(getattr(bpy, "context", None), "preferences", None)
    if prefs is None:
        return {}
    edit = getattr(prefs, "edit", None)
    system = getattr(prefs, "system", None)
    return {
        "undo_steps": int(getattr(edit, "undo_steps", 0)) if edit is not None else 0,
        "undo_memory_mb": int(getattr(edit, "undo_memory_limit", 0)) if edit is not None else 0,
        "memory_cache_mb": int(getattr(system, "memory_cache_limit", 0)) if system is not None else 0,
    }


def _reset_scene(bpy, *, stateless=True, environ=None):
    """Wipe scene back to empty startup while preserving low-RAM preferences and add-ons."""
    from . import headless_main, native_programs
    native_programs.cleanup_all()
    _clear_module_caches()
    # read_homefile(use_factory_startup=True, use_empty=True) keeps use_userdef=False (wm_files.cc),
    # unlike read_factory_settings which wipes user preferences and resets all add-ons.
    bpy.ops.wm.read_homefile(use_factory_startup=True, use_empty=True)
    for col in (bpy.data.objects, bpy.data.meshes, bpy.data.curves, bpy.data.hair_curves,
                bpy.data.armatures, bpy.data.actions, bpy.data.cameras, bpy.data.lights,
                bpy.data.materials, bpy.data.node_groups, bpy.data.images, bpy.data.collections):
        for blk in list(col):
            try:
                col.remove(blk, do_unlink=True)
            except Exception:  # noqa: BLE001
                pass
    native_programs.cleanup_all()
    _clear_module_caches()
    budget = headless_main.apply_memory_budget(bpy, stateless=stateless, environ=environ)
    try:
        bpy.context.preferences.filepaths.save_version = 0
        bpy.context.preferences.filepaths.file_preview_type = "NONE"
    except Exception:  # noqa: BLE001
        pass
    if _is_cpu_only(environ):
        from .server_worker_ops import enforce_cpu_cycles
        enforce_cpu_cycles(bpy, environ=environ)
    headless_main.reclaim_memory(bpy)
    return budget


def _is_cpu_only(environ=None):
    env = os.environ if environ is None else environ
    return str(env.get("ANGELO_CPU_ONLY") or "").strip().lower() in {"1", "true", "yes"}


def _detect_render_engines(bpy, *, environ=None):
    engines = ["CYCLES"]
    if _is_cpu_only(environ):
        return engines
    try:
        build_opt = getattr(bpy.app, "build_options", None)
        has_gpu = bool(
            getattr(build_opt, "opengl_backend", False)
            or getattr(build_opt, "metal_backend", False)
            or getattr(build_opt, "vulkan_backend", False)
        )
        if not has_gpu:
            sys_prefs = getattr(getattr(getattr(bpy, "context", None), "preferences", None), "system", None)
            backend = str(getattr(sys_prefs, "gpu_backend", "") or "").upper()
            has_gpu = backend in {"OPENGL", "METAL", "VULKAN"}
        if has_gpu:
            engines = ["BLENDER_WORKBENCH", "BLENDER_EEVEE", "CYCLES"]
    except Exception:  # noqa: BLE001
        pass
    return engines


def _capabilities(bpy, *, stateful=False, memory_budget=None, environ=None):
    from . import deformable_native_bridge, headless_main
    info = deformable_native_bridge.native_backend_info()
    live_budget = _read_effective_budget(bpy)
    ops = [
        "ping", "capabilities", "scene_program", "blockout_render",
        "cloth_sim", "batch_rig_export", "mesh_to_hair", "bake_maps", "fluid_sim",
    ]
    if stateful:
        ops.extend([
            "session_load", "session_save", "session_state", "session_tool",
            "session_preview_export", "session_export", "session_reset",
        ])
    return {
        "pid": os.getpid(),
        "stateful": bool(stateful),
        "cpu_only": _is_cpu_only(environ),
        "blender_version": list(bpy.app.version),
        "ffmpeg_supported": bool(getattr(bpy.app.ffmpeg, "supported", False)),
        "render_engines": _detect_render_engines(bpy, environ=environ),
        "deformable_backend": info,
        "memory_budget": live_budget or dict(memory_budget or {}),
        "rss_mb": headless_main.self_rss_mb(),
        "ops": ops,
    }


def _result_is_ok(res):
    if isinstance(res, dict):
        if res.get("success") is False or res.get("error"):
            return False
        pr = res.get("program_result")
        if isinstance(pr, dict) and (pr.get("success") is False or pr.get("error")):
            return False
    return True


class ServerWorkerHost:
    def __init__(self, bpy, endpoint, workspace_root, allowed_roots, *,
                 stateful=False, memory_budget=None, environ=None, scene_clean=False):
        self.bpy = bpy
        self.endpoint = endpoint
        self.workspace_root = Path(workspace_root).resolve()
        self.allowed_roots = tuple(Path(r).resolve() for r in allowed_roots)
        self.stateful = bool(stateful)
        self.memory_budget = dict(memory_budget or {})
        self.environ = dict(os.environ if environ is None else environ)
        self.preview_state = {}
        self._gpu_verdict = None
        self._gpu_ready = False
        self._obs_stores = {}
        self._scene_clean = bool(scene_clean)
        self.inbox = queue.Queue()
        self.unhealthy = False
        self.unhealthy_reason = ""

    def ensure_gpu(self):
        from . import headless_gpu_probe
        cpu_reason = headless_gpu_probe.cpu_only_override(self.environ)
        if _is_cpu_only(self.environ) or cpu_reason:
            raise RuntimeError(
                f"Offscreen GPU viewport capture is disabled on CPU-only authoring workers ({cpu_reason or 'ANGELO_CPU_ONLY=1'}); "
                "route GPU renders through the isolated GPU render pool"
            )
        if self._gpu_ready:
            return
        if self._gpu_verdict is None:
            from .worker_host import offscreen_draw_usable
            self._gpu_verdict = offscreen_draw_usable(self.bpy)
        usable, why = self._gpu_verdict
        if not usable:
            raise RuntimeError(
                f"Offscreen GPU viewport capture is unavailable in this headless worker ({why}); "
                "use shading='RENDERED' or inspect via scene/preview tools instead"
            )
        import gpu
        gpu.init()
        self._gpu_ready = True

    def observation_store(self, job_dir):
        key = str(Path(job_dir).resolve())
        store = self._obs_stores.get(key)
        if store is None:
            from .references import ReferenceStore
            obs_dir = Path(job_dir).resolve() / "_observations"
            obs_dir.mkdir(parents=True, exist_ok=True)
            store = ReferenceStore(str(obs_dir), OBSERVATION_SESSION_ID)
            self._obs_stores[key] = store
        return store

    def start_reader(self):
        threading.Thread(target=self._read_loop, daemon=True, name="AngeloServerWorkerInbox").start()

    def _read_loop(self):
        from .headless_pipe import PipeClosed
        try:
            while True:
                frame = self.endpoint.receive()
                self.inbox.put(("request", frame))
                frame = None
        except (PipeClosed, Exception) as exc:  # noqa: BLE001
            self.inbox.put(("ended", exc))

    def _confine_job_dir(self, raw_job_dir, job_id):
        if raw_job_dir:
            jd = Path(str(raw_job_dir)).resolve()
        else:
            safe_id = v300_path_guard.safe_filename(job_id or "anon", fallback="anon", max_len=64)
            owned_paths.entry_name(f"job-{safe_id}")
            jd = (self.workspace_root / f"job-{safe_id}").resolve()
        if not _is_within(jd, self.workspace_root) or jd == self.workspace_root:
            raise ValueError(f"job_dir escapes server workspace root: {raw_job_dir or job_id!r}")
        jd.mkdir(parents=True, exist_ok=True)
        return jd

    def _reset_preview_keep_version(self):
        prev_exports = int(self.preview_state.get("exports", 0))
        self.preview_state.clear()
        if prev_exports > 0:
            self.preview_state["exports"] = prev_exports

    def _handle(self, frame):
        from . import headless_main
        req = frame.get("request") or {}
        op = str(req.get("op") or "")
        job_id = str(req.get("job_id") or "")
        payload = req.get("payload") or {}
        if op in {"ping", "capabilities"}:
            caps = _capabilities(
                self.bpy, stateful=self.stateful, memory_budget=self.memory_budget, environ=self.environ,
            )
            caps["healthy"] = not self.unhealthy
            if self.unhealthy:
                caps["unhealthy_reason"] = self.unhealthy_reason
            return {
                "ok": not self.unhealthy, "op": op,
                "result": caps,
                "rss_mb": headless_main.self_rss_mb(),
                **({"error": self.unhealthy_reason, "worker_unhealthy": True} if self.unhealthy else {}),
            }
        job_dir = self._confine_job_dir(req.get("job_dir") or "", job_id)
        keep_scene = self.stateful and bool(payload.get("keep_scene", True))
        if not keep_scene and not self._scene_clean:
            self.memory_budget = _reset_scene(self.bpy, stateless=not self.stateful, environ=self.environ)
        self._scene_clean = False
        resp = None
        cleanup_error = None
        try:
            with v300_path_guard.server_confinement(job_dir, self.allowed_roots):
                window = first_live_window(self.bpy)
                if op == "scene_program":
                    prog_spec = payload.get("program") if isinstance(payload.get("program"), dict) else None
                    post_spec = prog_spec.get("post") if prog_spec and not prog_spec.get("rollback") else None
                    if isinstance(post_spec, dict) and isinstance(post_spec.get("preview"), dict):
                        if str(post_spec["preview"].get("shading") or "SOLID").upper() != "RENDERED":
                            self.ensure_gpu()
                    res = _op_scene_program(self.bpy, window, payload, job_dir, self.allowed_roots)
                elif op == "blockout_render":
                    res = _op_blockout_render(self.bpy, payload, job_dir, self.allowed_roots)
                elif op == "cloth_sim":
                    res = _op_cloth_sim(self.bpy, payload, job_dir, self.allowed_roots)
                elif op == "batch_rig_export":
                    res = _op_batch_rig_export(self.bpy, payload, job_dir, self.allowed_roots)
                elif op == "mesh_to_hair":
                    res = _op_mesh_to_hair(self.bpy, payload, job_dir, self.allowed_roots)
                elif op == "bake_maps":
                    from .server_worker_offload_ops import op_bake_maps
                    res = op_bake_maps(self.bpy, payload, job_dir, self.allowed_roots)
                elif op == "fluid_sim":
                    from .server_worker_offload_ops import op_fluid_sim
                    res = op_fluid_sim(self.bpy, payload, job_dir, self.allowed_roots)
                elif op == "session_state":
                    res = session_state_snapshot(self.bpy)
                elif op == "session_load":
                    res = op_session_load(
                        self.bpy, payload, job_dir, self.allowed_roots,
                        reset_fn=lambda b: _reset_scene(b, stateless=not self.stateful, environ=self.environ),
                        load_blend_fn=_load_input_blend_if_any, import_glb_fn=_import_glb_meshes,
                    )
                    self._reset_preview_keep_version()
                elif op == "session_save":
                    res = op_session_save(self.bpy, payload, job_dir)
                elif op == "session_export":
                    res = op_session_export(self.bpy, payload, job_dir, export_scene_fn=_export_scene_file)
                elif op == "session_preview_export":
                    res = op_session_preview_export(self.bpy, payload, job_dir, self.preview_state)
                elif op == "session_tool":
                    res = op_session_tool(
                        self, self.bpy, window, payload, job_dir, self.allowed_roots,
                        op_scene_program_fn=_op_scene_program,
                        op_blockout_render_fn=_op_blockout_render,
                        op_cloth_sim_fn=_op_cloth_sim,
                        op_mesh_to_hair_fn=_op_mesh_to_hair,
                        op_batch_rig_export_fn=_op_batch_rig_export,
                    )
                elif op == "session_reset":
                    self.memory_budget = _reset_scene(self.bpy, stateless=not self.stateful, environ=self.environ)
                    self._scene_clean = True
                    self._reset_preview_keep_version()
                    res = session_state_snapshot(self.bpy)
                else:
                    resp = {"ok": False, "op": op, "error": f"Unknown server worker op: {op!r}", "error_code": "UNKNOWN_OP"}
                    return resp
                if isinstance(res, dict) and (res.get("verified") in ("skipped", False) or res.get("verdict") == "unverified"):
                    res["upload_ready"] = False
                ok = _result_is_ok(res)
                resp = {"ok": ok, "op": op, "result": res, "rss_mb": headless_main.self_rss_mb()}
                if not ok and isinstance(res, dict):
                    err = res.get("error") or (res.get("program_result") or {}).get("error")
                    if err:
                        resp["error"] = str(err)
        finally:
            if not keep_scene:
                try:
                    self.memory_budget = _reset_scene(self.bpy, stateless=not self.stateful, environ=self.environ)
                    self._scene_clean = True
                except Exception as exc:  # noqa: BLE001
                    self._scene_clean = False
                    cleanup_error = exc
                    self.unhealthy = True
                    self.unhealthy_reason = f"cleanup_failed: {exc}"
        if cleanup_error is not None:
            if resp is None:
                raise cleanup_error
            resp["worker_unhealthy"] = True
            resp["cleanup_error"] = str(cleanup_error)
        return resp

    def _dispatch_one(self, item):
        seq = item.get("seq")
        try:
            resp = self._handle(item)
        except Exception as exc:  # noqa: BLE001
            resp = {"ok": False, "error": str(exc), "error_code": type(exc).__name__}
        if self.unhealthy and isinstance(resp, dict):
            resp.setdefault("worker_unhealthy", True)
            resp.setdefault("cleanup_error", self.unhealthy_reason)
        try:
            self.endpoint.send({"seq": seq, "response": resp})
        except external_cli_protocol.FrameError as exc:
            self.endpoint.send({
                "seq": seq,
                "response": {"ok": False, "error": str(exc), "error_code": "LIMIT_EXCEEDED"},
            })

    def run(self):
        self.start_reader()
        self.endpoint.send({
            "seq": 0,
            "ready": _capabilities(
                self.bpy, stateful=self.stateful, memory_budget=self.memory_budget, environ=self.environ,
            ),
        })
        while True:
            kind, item = self.inbox.get()
            if kind == "ended":
                return
            self._dispatch_one(item)
            item = None
            if self.unhealthy:
                return


def main(argv, environ=None):
    environ = os.environ if environ is None else environ
    options = parse_args(argv)
    private = _ensure_private_dir(options.private, environ)
    owned_paths.own(private)
    try:
        import bpy
        from . import ui, worker_channel
        from .headless_main import _prepare_preferences, _register, apply_memory_budget
        endpoint = worker_channel.connect(options.channel)
        try:
            headless_preferences.protect(bpy)
            _prepare_preferences(bpy)
            budget = apply_memory_budget(bpy, stateless=not options.stateful, environ=environ)
            bpy.context.preferences.filepaths.save_version = 0
            _register(bpy, ui)
            budget = _reset_scene(bpy, stateless=not options.stateful, environ=environ)
            import gc
            gc.collect()
            gc.freeze()
            try:
                host = ServerWorkerHost(
                    bpy, endpoint, options.workspace, options.allow_input_root,
                    stateful=options.stateful, memory_budget=budget, environ=environ, scene_clean=True,
                )
                host.run()
            finally:
                gc.unfreeze()
        finally:
            endpoint.close()
    finally:
        owned_paths.remove_tree(private)
