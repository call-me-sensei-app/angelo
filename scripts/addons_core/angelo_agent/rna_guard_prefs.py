# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Human artist preferences for v3.2.0 Strict RNA Guardrails and Automatic Scene QA.

``NO_NUMPY_OK``: lightweight preferences mixin registered with ``ANGELO_Preferences``.
Syncs ``strict_rna_guardrails`` to C's ``_bpy._angelo_guard.set_strict_rna`` atomic flag
and honors ``ANGELO_STRICT_RNA`` / ``ANGELO_AUTO_QA`` environment overrides.
"""

import os
import threading

from . import grant_guard

try:
    from bpy.props import BoolProperty
except ImportError:  # Host-test fallback outside Blender.
    def BoolProperty(**kwargs):
        return kwargs

STRICT_RNA_ENV = "ANGELO_STRICT_RNA"
AUTO_QA_ENV = "ANGELO_AUTO_QA"

# Main-thread-refreshed cache so background worker lanes (AngeloWorkerLane) never touch bpy.context.preferences.
_CACHED_STRICT_RNA = True
_CACHED_AUTO_QA = True


def _preferences():
    if threading.current_thread() is not threading.main_thread():
        return None
    try:
        import bpy
        addon = bpy.context.preferences.addons.get(__package__)
    except Exception:  # noqa: BLE001
        return None
    return getattr(addon, "preferences", None)


def _env_bool(name):
    val = os.environ.get(name, "").strip().lower()
    if val in ("0", "false", "no", "off"):
        return False
    if val in ("1", "true", "yes", "on"):
        return True
    return None


def strict_rna_enabled():
    """Return whether C++ RNA write guardrails are enabled (default True)."""
    global _CACHED_STRICT_RNA
    override = _env_bool(STRICT_RNA_ENV)
    if override is not None:
        return override
    if threading.current_thread() is not threading.main_thread():
        return _CACHED_STRICT_RNA
    prefs = _preferences()
    if prefs is None or not hasattr(prefs, "strict_rna_guardrails"):
        return _CACHED_STRICT_RNA
    _CACHED_STRICT_RNA = bool(getattr(prefs, "strict_rna_guardrails", True))
    return _CACHED_STRICT_RNA


def auto_qa_enabled():
    """Return whether post-edit Automatic Scene QA is enabled (default True)."""
    global _CACHED_AUTO_QA
    override = _env_bool(AUTO_QA_ENV)
    if override is not None:
        return override
    if threading.current_thread() is not threading.main_thread():
        return _CACHED_AUTO_QA
    prefs = _preferences()
    if prefs is None or not hasattr(prefs, "auto_qa_enabled"):
        return _CACHED_AUTO_QA
    _CACHED_AUTO_QA = bool(getattr(prefs, "auto_qa_enabled", True))
    return _CACHED_AUTO_QA


def sync_strict_rna():
    """Push the effective Strict RNA Guardrails flag into C's ``_bpy._angelo_guard``."""
    on = strict_rna_enabled()
    auto_qa_enabled()
    try:
        import _bpy
        guard = getattr(_bpy, "_angelo_guard", None)
        setter = getattr(guard, "set_strict_rna", None) if guard is not None else None
        if callable(setter):
            setter(bool(on))
    except Exception:  # noqa: BLE001
        pass
    return on


def _update_strict_rna(prefs, _context):
    global _CACHED_STRICT_RNA
    val = bool(getattr(prefs, "strict_rna_guardrails", True))
    if not val and grant_guard.script_running():
        # Never allow an active confined script to disable RNA guardrails.
        try:
            setattr(prefs, "strict_rna_guardrails", True)
        except Exception:  # noqa: BLE001
            pass
        print("Angelo: Strict RNA guardrails cannot be turned off while an agent script is running.")
        return
    _CACHED_STRICT_RNA = val
    sync_strict_rna()


def _update_auto_qa(prefs, _context):
    global _CACHED_AUTO_QA
    val = bool(getattr(prefs, "auto_qa_enabled", True))
    if not val and grant_guard.script_running():
        try:
            setattr(prefs, "auto_qa_enabled", True)
        except Exception:  # noqa: BLE001
            pass
        print("Angelo: Automatic Scene QA cannot be turned off while an agent script is running.")
        return
    _CACHED_AUTO_QA = val


class RnaGuardPreferences:
    strict_rna_guardrails: BoolProperty(
        name="Strict RNA guardrails",
        default=True,
        update=_update_strict_rna,
        description="Block confined agent scripts from mutating linked library assets, driven properties, "
                    "NaN/Inf numbers, out-of-range settings, or misspelled RNA attributes",
    )
    auto_qa_enabled: BoolProperty(
        name="Automatic Scene QA",
        default=True,
        update=_update_auto_qa,
        description="Run fast BVH4 mesh integrity and clearance QA after agent edits to catch self-intersections, "
                    "degenerate faces, and contact regressions automatically",
    )


def draw_preferences(layout, prefs):
    """Draw script protection, Strict RNA guardrails, and Automatic Scene QA switches."""
    if prefs is None:
        return
    layout.prop(prefs, "strict_script_protection")
    if hasattr(prefs, "strict_rna_guardrails"):
        layout.prop(prefs, "strict_rna_guardrails")
    if hasattr(prefs, "auto_qa_enabled"):
        layout.prop(prefs, "auto_qa_enabled")


def _on_prefs_read(*_args):
    sync_strict_rna()


def register():
    from . import prefs_reload
    sync_strict_rna()
    if _on_prefs_read not in prefs_reload.READ_LISTENERS:
        prefs_reload.READ_LISTENERS.append(_on_prefs_read)


def unregister():
    from . import prefs_reload
    if _on_prefs_read in prefs_reload.READ_LISTENERS:
        prefs_reload.READ_LISTENERS.remove(_on_prefs_read)
