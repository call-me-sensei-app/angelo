# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Angelo Link's live layer, seen from Python: the Angelo Link Live plugin's native module (C++,
``unreal.AngeloLinkLiveLibrary``) shows Angelo's live .glb in place of the linked asset's instances in the open level,
without changing the level or the asset, and keeps a background editor ticking while a session is live.

When that plugin isn't enabled (no binary for this engine version), ``available()`` is False and the link stays
durable: Angelo is told so in the handshake and sends no live scenes.
"""

import os
import shutil
import tempfile

import unreal

MIN_VERSION = (0, 1)   # The oldest native module this Python drives.
_state = {"folder": None, "cage_slot": 0}


def library():
    """The native live layer, or None when it isn't loaded (or is older than this Python)."""
    native = getattr(unreal, "AngeloLinkLiveLibrary", None)
    if native is None:
        return None
    try:
        version = tuple(int(part) for part in str(native.live_version()).split(".")[:2])
    except Exception:
        return None
    return native if version >= MIN_VERSION else None


def available():
    return library() is not None


def supports_cage_stream():
    native = library()
    return native is not None and hasattr(native, "update_preview_cage")


def _write_atomic_pingpong(stem, ext, payload):
    if _state["folder"] is None or not os.path.isdir(_state["folder"]):
        _state["folder"] = tempfile.mkdtemp(prefix="angelo-link-live-")
        _on_exit()
    # Ping-pong slot filenames prevent Windows AV/indexer file-lock contention during rapid 60fps streaming.
    slot = _state["cage_slot"] & 1
    _state["cage_slot"] = slot ^ 1
    path = os.path.join(_state["folder"], f"{stem}_{slot}.{ext}")
    part = path + ".part"
    try:
        with open(part, "wb") as handle:
            handle.write(payload)
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    return path


def set_cage_topology(payload, object_name=""):
    """Register an AGCT v1 base-cage topology handshake for exact vertex/UV correspondence."""
    native = library()
    if native is None or not hasattr(native, "set_preview_cage_topology"):
        return False, "This editor live layer does not support cage topology handshake."
    if not payload or len(payload) < 24:
        return False, "Empty or truncated AGCT topology payload."
    path = _write_atomic_pingpong("live_cage_topo", "agct", payload)
    # C++ returns int32 (0 ok, -1 error) + FString& Error so Unreal Python reliably unpacks (rc, error).
    rc, error = native.set_preview_cage_topology(path, str(object_name or ""))
    return int(rc) >= 0, str(error or "")


def update_cage(payload, subdiv_level=1):
    """Apply an AGCD v1 binary base-cage delta frame in place with optional Unreal-side subdivision (0..3)."""
    native = library()
    if native is None or not hasattr(native, "update_preview_cage"):
        return -1, "This editor live layer does not support cage streaming."
    if not payload or len(payload) < 24:
        return -1, "Empty or truncated AGCD cage payload."
    path = _write_atomic_pingpong("live_cage", "agcd", payload)
    subdiv = max(0, min(3, int(subdiv_level)))
    count, error = native.update_preview_cage(path, subdiv)
    return int(count), str(error or "")


def show(package, payload):
    """Show Angelo's live .glb ``payload`` in place of ``package``'s instances: (instances showing it, or -1 with the
    error text when it couldn't be shown).
    The file is written to an owner-only folder of this editor's (GLTFCore reads files, not memory) and replaced in
    one step, so the native reader never sees half a scene."""
    native = library()
    if native is None:
        return -1, "This editor has no live layer."
    if _state["folder"] is None or not os.path.isdir(_state["folder"]):
        _state["folder"] = tempfile.mkdtemp(prefix="angelo-link-live-")   # Mode 0700; the user's own %TEMP% on Windows.
        _on_exit()
    path = os.path.join(_state["folder"], "live.glb")
    try:
        with open(path + ".part", "wb") as handle:
            handle.write(payload)
        os.replace(path + ".part", path)
    finally:
        if os.path.exists(path + ".part"):
            os.remove(path + ".part")
    count, error = native.show_preview(path, package)
    return int(count), str(error or "")


def _remove_files():
    folder, _state["folder"] = _state["folder"], None
    if folder:
        shutil.rmtree(folder, ignore_errors=True)


def _on_exit():
    """Remove the scene files when the editor quits (the link is never stopped then). Files only: the native module
    drops its previews itself before the editor tears its world down."""
    if not _state.get("exit_hooked"):
        _state["exit_hooked"] = True
        try:
            unreal.register_python_shutdown_callback(_remove_files)
        except Exception:
            import atexit
            atexit.register(_remove_files)


def count():
    native = library()
    return int(native.preview_count()) if native is not None else 0


def clear():
    native = library()
    if native is not None:
        native.clear_preview()


def set_live(on):
    native = library()
    if native is not None:
        native.set_session_live(bool(on))


def set_preview_material_params(material_name, params):
    """Patch PBR parameters live onto visible transient preview MIDs via C++ AngeloLinkLiveLibrary."""
    import json
    native = library()
    if native is None or not material_name or not params or not hasattr(native, "set_preview_material_params"):
        return 0
    try:
        return int(native.set_preview_material_params(str(material_name), json.dumps(params)))
    except Exception:
        return 0


def set_play_sync_collision(enabled):
    native = library()
    if native is not None and hasattr(native, "set_play_sync_collision"):
        native.set_play_sync_collision(bool(enabled))


def shutdown():
    """End everything live: previews, the unthrottled tick, the scene files."""
    clear()
    set_live(False)
    _remove_files()
