# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Persistent user preference for default left-to-right Node Editor auto-layout (NO_NUMPY_OK).

Mixed into ``ui.ANGELO_Preferences`` (mirroring ``camera_preview_setting``) so the setting
applies across every file and editor on macOS, Windows, and Linux. Enabled by default so
newly created and agent-built node graphs always distribute cleanly left-to-right without
overlapping nodes.
"""

try:
    from bpy.props import BoolProperty
except ImportError:
    BoolProperty = None

DEFAULT_AUTO_ARRANGE = True
_FALLBACK_ENABLED = DEFAULT_AUTO_ARRANGE


if BoolProperty is not None:
    class NodeLayoutPreferences:
        auto_arrange_nodes: BoolProperty(
            name="Auto-arrange node graphs left-to-right",
            default=DEFAULT_AUTO_ARRANGE,
            description="Automatically distribute newly created or agent-built node graphs left-to-right "
                        "without overlapping nodes across Shader, Geometry Nodes, Compositor, and Texture editors",
        )
else:
    class NodeLayoutPreferences:
        auto_arrange_nodes = DEFAULT_AUTO_ARRANGE


def _preferences():
    try:
        import bpy
        addon = bpy.context.preferences.addons.get(__package__)
    except Exception:  # noqa: BLE001 - unreadable context/headless stand-in falls back to default.
        return None
    return getattr(addon, "preferences", None)


def enabled():
    """True when default left-to-right auto-arrangement is enabled (defaults to True)."""
    prefs = _preferences()
    if prefs is None or not hasattr(prefs, "auto_arrange_nodes"):
        return _FALLBACK_ENABLED
    return bool(prefs.auto_arrange_nodes)


def set_enabled(value):
    """Toggle default auto-arrangement and mark Blender preferences dirty for persistence."""
    global _FALLBACK_ENABLED
    flag = bool(value)
    _FALLBACK_ENABLED = flag
    prefs = _preferences()
    if prefs is None or not hasattr(prefs, "auto_arrange_nodes"):
        return
    if prefs.auto_arrange_nodes != flag:
        prefs.auto_arrange_nodes = flag
        try:
            import bpy
            bpy.context.preferences.is_dirty = True
        except Exception:  # noqa: BLE001
            pass
