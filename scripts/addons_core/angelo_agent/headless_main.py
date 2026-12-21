# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a worker Blender (``worker_main``, inside ``Angelo --background``) sets up before its first load.

It registers only what its calls use (the approval and commit operators, the program handlers, document and scene
tracking; no chat, sign-in, provider, catalog or timer) and keeps the document as a window does (Undo history, saved
state). Until 2.0.1 the MCP launcher's headless child shared it; that child is gone (doc/angelo/external_mcp.rst,
"What changed").
"""

import gc
import os
import sys

UNDO_STEPS = 8   # Undo steps a background process keeps: enough for a commit's own step, bounded memory.
STATELESS_UNDO_STEPS = 2   # Blender RNA clamps enabled global Undo steps to >= 2 (rna_userdef.cc).
DEFAULT_UNDO_MEMORY_MB = 256   # Caps Blender's otherwise unlimited (0) undo memory in headless sessions.
STATELESS_UNDO_MEMORY_MB = 64
DEFAULT_MEMORY_CACHE_MB = 512   # Caps Blender's default 4096 MB sequencer/compositor cache in headless sessions.
STATELESS_MEMORY_CACHE_MB = 256
APPLY_OPERATORS = ("angelo.apply_approved_tool", "angelo.apply_approved_script")


def apply_operators(ui):
    """The window's own classes for applying an approved tool and an approved script (``ui.CLASSES``): a worker
    dispatches through the same operators, so an approved call runs there exactly as in the window (break-it review
    H1: the script one was missing, so every approved run failed in a real background Blender)."""
    found = {getattr(cls, "bl_idname", ""): cls for cls in ui.CLASSES}
    return tuple(found[name] for name in APPLY_OPERATORS)


def _register(bpy, ui):
    """Only what a worker's calls use; the add-on itself (chat, sign-in, timers) is never enabled here."""
    from . import agent_workspace_ui, native_programs, rna_guard_prefs
    from .blender_tools import track_scene_changes
    from .program_cleanup import retire_native_residue_after_load
    ui.fresh_preference_definitions()   # As imported (preference_definitions).
    for cls in (ui.ANGELO_Preferences, ui.ANGELO_OT_approve) + apply_operators(ui):
        bpy.utils.register_class(cls)
    if ui.__package__ not in bpy.context.preferences.addons:
        bpy.context.preferences.addons.new().module = ui.__package__
    rna_guard_prefs.sync_strict_rna()
    agent_workspace_ui.register()
    native_programs.register()
    from . import foliage_ops
    for cls in foliage_ops.HEADLESS_CLASSES:
        if not getattr(cls, "is_registered", False):
            bpy.utils.register_class(cls)
    if not hasattr(bpy.types.WindowManager, "angelo_foliage_studio"):
        bpy.types.WindowManager.angelo_foliage_studio = bpy.props.PointerProperty(
            type=foliage_ops.ANGELO_PG_foliage_studio)

    @bpy.app.handlers.persistent
    def after_load(_):
        retire_native_residue_after_load(ui.document_key())
    bpy.app.handlers.load_pre.append(ui.document_load_pre)
    bpy.app.handlers.load_post.append(after_load)
    bpy.app.handlers.depsgraph_update_post.append(track_scene_changes)
    from . import script_confinement_blender   # Agent scripts run confined here too (script_confinement.rst).
    script_confinement_blender.install_app(bpy)
    script_confinement_blender.register_fixed_folders()
    import os
    from . import strict_flag   # Before any agent code: the flag of the Angelo that started it (no preferences here).
    if strict_flag.from_environment(os.environ):   # Its own preference says so too, should anything sync it.
        bpy.context.preferences.addons[ui.__package__].preferences.strict_script_protection = True
    from . import wrapped_op_seal   # Last: the agent's wrapped operators registered and sealed as the worker starts,
    wrapped_op_seal.ensure_sealed()   # never on the person's first turn (AUD-PB-01).


def _prepare_preferences(bpy):
    """Before the first load (parallel-agent workers share it): no thumbnails; Undo and saved state as in a window."""
    from .program_undo import keep_background_document
    paths = bpy.context.preferences.filepaths
    paths.file_preview_type = 'NONE'   # No thumbnail render on save.
    edit = bpy.context.preferences.edit
    # A native commit needs Global Undo and at least one step; nothing here undoes past a reload, and the person's
    # count (0 refuses every commit, up to 256 holds that many whole-file steps) is theirs to set in the window. The
    # preferences are protected, so neither is ever saved.
    edit.use_global_undo, edit.undo_steps = True, UNDO_STEPS
    # Every load this process makes (its part file, each reload) then starts that document's own Undo
    # history and reads as saved, as a window's load does, and so does every save: native commits (programs,
    # recipes) need its active step, and angelo_blend_file's unsaved_changes is then true only for unsaved edits.
    if not keep_background_document():
        print("Angelo worker: this Angelo keeps no Undo history in background, so staged programs and recipes "
              "cannot apply", file=sys.stderr)


def _int_env(environ, key, default, minimum, maximum):
    raw = str((environ or {}).get(key, "")).strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


def apply_memory_budget(bpy, *, stateless=False, undo_steps=None, undo_memory_mb=None,
                        memory_cache_mb=None, environ=None):
    """Apply bounded Undo and system cache ceilings for low-RAM headless/server Blender processes.

    Returns the effective limits applied so callers can report or assert them.
    """
    env = os.environ if environ is None else environ
    default_steps = STATELESS_UNDO_STEPS if stateless else UNDO_STEPS
    default_undo_mb = STATELESS_UNDO_MEMORY_MB if stateless else DEFAULT_UNDO_MEMORY_MB
    default_cache_mb = STATELESS_MEMORY_CACHE_MB if stateless else DEFAULT_MEMORY_CACHE_MB

    eff_steps = (
        max(2, min(64, int(undo_steps)))
        if undo_steps is not None
        else _int_env(env, "ANGELO_HEADLESS_UNDO_STEPS", default_steps, 2, 64)
    )
    eff_undo_mb = (
        max(16, min(4096, int(undo_memory_mb)))
        if undo_memory_mb is not None
        else _int_env(env, "ANGELO_HEADLESS_UNDO_MEMORY_MB", default_undo_mb, 16, 4096)
    )
    eff_cache_mb = (
        max(64, min(8192, int(memory_cache_mb)))
        if memory_cache_mb is not None
        else _int_env(env, "ANGELO_HEADLESS_MEMORY_CACHE_MB", default_cache_mb, 64, 8192)
    )

    prefs = bpy.context.preferences
    edit = prefs.edit
    edit.use_global_undo = True
    edit.undo_steps = eff_steps
    if hasattr(edit, "undo_memory_limit"):
        edit.undo_memory_limit = eff_undo_mb
    system = getattr(prefs, "system", None)
    if system is not None and hasattr(system, "memory_cache_limit"):
        system.memory_cache_limit = eff_cache_mb
    actual_steps = int(getattr(edit, "undo_steps", eff_steps))
    actual_undo_mb = int(getattr(edit, "undo_memory_limit", eff_undo_mb)) if hasattr(edit, "undo_memory_limit") else eff_undo_mb
    actual_cache_mb = (
        int(getattr(system, "memory_cache_limit", eff_cache_mb))
        if (system is not None and hasattr(system, "memory_cache_limit"))
        else eff_cache_mb
    )
    return {
        "undo_steps": actual_steps,
        "undo_memory_mb": actual_undo_mb,
        "memory_cache_mb": actual_cache_mb,
    }


def reclaim_memory(bpy):
    """Drain offscreen GPU pools, C++/Metal sim scratch pools, Python caches, orphans & GC."""
    for mod_name, fn_name in (
        ("view_capture_pool", "drain"),
        ("tactile_hand_feel", "_clear_bvh_cache"),
        ("mograph_fields_audio", "_on_fields_load_post"),
        ("shader_node_previews", "clear_preview_cache"),
        ("scene_checkpoint_ops", "clear_all_checkpoints"),
        ("hair_collision_native", "clear_hair_bvh_cache"),
        ("pbr_udim_stream", "clear_pbr_stream_caches"),
        ("gpu_sim_v31_bridge", "purge_gpu_sim_pool"),
    ):
        mod = sys.modules.get(f"{__package__}.{mod_name}")
        if mod is not None:
            fn = getattr(mod, fn_name, None)
            if callable(fn):
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
    data = getattr(bpy, "data", None)
    purge = getattr(data, "orphans_purge", None) if data is not None else None
    if callable(purge):
        try:
            purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
        except TypeError:
            try:
                purge()
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass
    gc.collect()


def _darwin_task_rss_mb():
    """Zero-fork Mach task_info(MACH_TASK_BASIC_INFO) RSS lookup on macOS (~100x faster than `ps`)."""
    import ctypes

    class _TimeValue(ctypes.Structure):
        _fields_ = [("seconds", ctypes.c_int32), ("microseconds", ctypes.c_int32)]

    class _MachTaskBasicInfo(ctypes.Structure):
        _fields_ = [
            ("virtual_size", ctypes.c_uint64),
            ("resident_size", ctypes.c_uint64),
            ("resident_size_max", ctypes.c_uint64),
            ("user_time", _TimeValue),
            ("system_time", _TimeValue),
            ("policy", ctypes.c_int32),
            ("suspend_count", ctypes.c_int32),
        ]

    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    lib.mach_task_self.restype = ctypes.c_uint32
    lib.task_info.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    lib.task_info.restype = ctypes.c_int
    info = _MachTaskBasicInfo()
    count = ctypes.c_uint32(ctypes.sizeof(info) // 4)
    # MACH_TASK_BASIC_INFO == 20
    if lib.task_info(lib.mach_task_self(), 20, ctypes.byref(info), ctypes.byref(count)) == 0 and info.resident_size:
        return round(float(info.resident_size) / (1024.0 * 1024.0), 2)
    return None


def self_rss_mb():
    """Return this process's current Resident Set Size in MiB, or None if unavailable."""
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/self/status", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        kb = int(line.split()[1])
                        return round(kb / 1024.0, 2)
        except (OSError, ValueError, IndexError):
            pass
    if sys.platform == "darwin":
        try:
            mb = _darwin_task_rss_mb()
            if mb is not None:
                return mb
        except Exception:  # noqa: BLE001
            pass
    try:
        import resource
        raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        divisor = (1024.0 * 1024.0) if sys.platform == "darwin" else 1024.0
        return round(raw / divisor, 2)
    except Exception:  # noqa: BLE001
        return None
