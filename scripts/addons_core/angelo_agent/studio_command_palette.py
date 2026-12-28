# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Studio Hub Workspace Docks, Project Output Defaults & Fuzzy Studio Command Palette (NO_NUMPY_OK)."""

from pathlib import Path
import sys
import tempfile

from .ui_text import iface_, n_, rpt_

COULD_NOT_OPEN = n_("Could not open {tool}: {reason}")

WORKSPACE_DOCKS = (
    ("ALL", n_("All Studios")),
    ("VFX", n_("VFX & Compositing")),
    ("LOOKDEV", n_("Lookdev & Paint")),
    ("MOTION", n_("Motion Graphics & Fields")),
    ("PHYSICS", n_("Physics & Fluids")),
    ("CHARACTER", n_("Character & Groom")),
    ("PIPELINE", n_("Game, Arch & Pipeline")),
)

from .ui_shell.projections import project_studio_commands

STUDIO_COMMANDS = project_studio_commands()


def resolve_project_output_dir(subdir="Exports", custom_path="", filename=""):
    """Resolve a user-friendly export folder or file path without hardcoded /tmp defaults.

    Priority: active server confinement job_dir -> explicit custom_path -> configured Places Exports folder
    -> saved .blend project folder -> active chat file workspace -> tempfile.gettempdir()/Angelo_Exports fallback.
    """
    from .v300_path_guard import current_server_scope
    scope = current_server_scope()
    if scope is not None:
        base = Path(scope[0])
        if custom_path and str(custom_path).strip():
            raw = Path(str(custom_path).strip())
            target = raw if raw.is_absolute() else (base / raw)
        else:
            target = base / subdir if subdir else base
        return str(target / filename) if filename else str(target)

    cleaned = str(custom_path or "").strip()
    if cleaned:
        cand = Path(cleaned).expanduser()
        if cand.is_absolute():
            return str(cand / filename) if filename else str(cand)

    places_exports = None
    try:
        from . import places_card
        raw_exports = places_card.place_for("exports", default=False)
        if raw_exports:
            places_exports = Path(raw_exports).expanduser().resolve()
    except Exception:
        places_exports = None

    if places_exports is not None:
        if cleaned:
            target = places_exports / cleaned
        else:
            sub = str(subdir or "").strip().strip("/\\")
            if sub.lower() == "exports":
                sub = ""
            elif sub.lower().startswith(("exports/", "exports\\")):
                sub = sub[8:]
            target = (places_exports / sub) if sub else places_exports
        return str(target / filename) if filename else str(target)

    project_root = None
    try:
        import bpy
        fp = getattr(getattr(bpy, "data", None), "filepath", "") or ""
        if fp:
            project_root = Path(fp).expanduser().resolve().parent
    except Exception:
        project_root = None
    if project_root is None:
        try:
            from .ui import get_controller
            ctrl = get_controller()
            root = getattr(getattr(ctrl, "files", None), "root", None)
            if root:
                project_root = Path(root).expanduser().resolve()
        except Exception:
            project_root = None
    if project_root is None:
        project_root = Path(tempfile.gettempdir()) / "Angelo_Exports"

    if cleaned:
        target = project_root / cleaned
    else:
        target = (project_root / subdir) if subdir else project_root
    return str(target / filename) if filename else str(target)


def search_studio_commands(query="", dock="ALL", profile_id=None):
    """Fuzzy filter studio commands by keyword query and Workspace Dock, ranked by active Workspace Focus."""
    from . import workspace_focus

    q = str(query or "").strip().lower()
    dk = str(dock or "ALL").upper()
    pid = profile_id if profile_id is not None else workspace_focus.active_profile_id()
    sec = () if profile_id is not None else workspace_focus.active_profile_ids()[1:]
    out = []
    for item in STUDIO_COMMANDS:
        if dk != "ALL" and item["dock"] != dk:
            if not (dk == "VFX" and "VFX_FILM" in (item.get("profiles") or ())):
                continue
        lbl = str(iface_(item["label"])).lower()
        hay = f"{item['id']} {lbl} {item['keywords']}".lower()
        if not q or all(tok in hay for tok in q.split()):
            out.append(item)
    return workspace_focus.rank_studio_commands(out, profile_id=pid, secondary=sec)


def focused_studio_commands(profile_id=None, limit=6):
    """Return top pinned/recommended studio commands for ``profile_id`` (never hides other studios)."""
    return search_studio_commands("", dock="ALL", profile_id=profile_id)[:max(1, int(limit))]


def open_studio_command(command_id, target_tab=""):
    """Invoke the corresponding studio card operator in Blender (or return action catalog matches headless)."""
    from . import workspace_focus

    for item in STUDIO_COMMANDS:
        if item["id"] == command_id:
            op_id = item.get("operator", "")
            tab_arg = str(
                target_tab or item.get("target_tab") or workspace_focus.preferred_tab_for(item.get("card_kind")) or ""
            ).strip()
            invoked = False
            error = ""
            cancelled = False
            try:
                import bpy
            except ImportError:
                bpy = None
            if bpy is not None:
                try:
                    if "." not in op_id:
                        error = f"Invalid studio operator id: {op_id!r}"  # i18n: technical fallback detail
                    else:
                        ns, name = op_id.split(".", 1)
                        op_fn = getattr(getattr(bpy.ops, ns, None), name, None)
                        if op_fn is None:
                            error = f"Operator {op_id} is not registered"  # i18n: technical fallback detail
                        elif not op_fn.poll():
                            error = f"Operator {op_id} cannot run in the current context"  # i18n: technical fallback detail
                        else:
                            if tab_arg:
                                try:
                                    op_res = op_fn("INVOKE_DEFAULT", target_tab=tab_arg)
                                except TypeError:
                                    op_res = op_fn("INVOKE_DEFAULT")
                            else:
                                op_res = op_fn("INVOKE_DEFAULT")
                            if isinstance(op_res, set) and (op_res & {"RUNNING_MODAL", "FINISHED"}):
                                invoked = True
                            else:
                                cancelled = bool(isinstance(op_res, set) and "CANCELLED" in op_res)
                                error = f"Operator {op_id} returned {op_res!r}"  # i18n: technical fallback detail
                except Exception as exc:  # noqa: BLE001 - report operator failures cleanly to caller/UI
                    invoked = False
                    error = f"{type(exc).__name__}: {exc}"
            res = {"opened": item["id"], "card_kind": item["card_kind"], "operator": op_id,
                   "dock": item["dock"], "invoked": invoked}
            if tab_arg:
                res["target_tab"] = tab_arg
            if error:
                res["error"] = error
            if cancelled:
                res["cancelled"] = True
            if item.get("catalog_query"):
                from .agent_catalog_ux import search_action_catalog
                res["catalog"] = search_action_catalog(query=item["catalog_query"], limit=8)["matches"]
            return res
    return {"opened": False, "invoked": False, "error": f"Unknown studio command: {command_id}"}  # i18n: machine-facing error


_PALETTE_ITEMS_CACHE = {}


def _palette_items(_self, _context):
    # Cache per (active UI language, active Workspace Focus) so Blender's EnumProperty C string pointers never dangle.
    from . import workspace_focus

    lang_key = str(iface_(STUDIO_COMMANDS[0]["label"])) if STUDIO_COMMANDS else ""
    pid = workspace_focus.active_profile_id()
    cache_key = (lang_key, pid)
    cached = _PALETTE_ITEMS_CACHE.get(cache_key)
    if cached is None:
        ordered = search_studio_commands("", dock="ALL", profile_id=pid)
        cached = [(it["id"], str(iface_(it["label"])), it["keywords"][:240].strip()) for it in ordered]
        _PALETTE_ITEMS_CACHE[cache_key] = cached
    return cached


def _make_palette_operator():
    import bpy

    class ANGELO_OT_studio_command_palette(bpy.types.Operator):
        """Search and launch any Angelo Studio card or workflow"""

        bl_idname = "angelo.studio_command_palette"
        bl_label = "Studio Command Palette"
        bl_description = "Search and launch any Angelo Studio tool card"
        bl_property = "command_id"

        command_id: bpy.props.EnumProperty(name="Studio Tool", items=_palette_items)

        def invoke(self, context, _event):
            context.window_manager.invoke_search_popup(self)
            return {"RUNNING_MODAL"}

        def execute(self, _context):
            res = open_studio_command(self.command_id)
            if not res.get("invoked"):
                reason = res.get("error") or str(res.get("operator") or self.command_id)
                self.report({"WARNING"}, rpt_(COULD_NOT_OPEN, tool=str(self.command_id), reason=reason))
                return {"CANCELLED"}
            return {"FINISHED"}

    return ANGELO_OT_studio_command_palette


_CLASSES = ()
_KEYMAPS = []
PALETTE_SHORTCUTS = (
    {"type": "K", "value": "PRESS", "ctrl": True, "shift": True},
    {"type": "K", "value": "PRESS", "oskey": True, "shift": True},
)


def register_keymaps(keyconfig=None):
    """Register collision-free Ctrl+Shift+K / Cmd+Shift+K shortcuts in 3D View for Studio Command Palette."""
    if keyconfig is None:
        try:
            import bpy
            wm = getattr(getattr(bpy, "context", None), "window_manager", None)
            keyconfig = getattr(getattr(wm, "keyconfigs", None), "addon", None)
        except Exception:
            keyconfig = None
    if keyconfig is None:
        return []
    km = keyconfig.keymaps.new(name="3D View", space_type="VIEW_3D")
    specs = PALETTE_SHORTCUTS if sys.platform == "darwin" else PALETTE_SHORTCUTS[:1]
    added = []
    for chord in specs:
        already = any(
            getattr(item, "idname", "") == "angelo.studio_command_palette"
            and getattr(item, "type", "") == chord["type"]
            and bool(getattr(item, "ctrl", False)) == bool(chord.get("ctrl", False))
            and bool(getattr(item, "oskey", False)) == bool(chord.get("oskey", False))
            and bool(getattr(item, "shift", False)) == bool(chord.get("shift", False))
            for item in getattr(km, "keymap_items", ())
        )
        if already:
            continue
        mods = {k: v for k, v in chord.items() if k in {"ctrl", "alt", "shift", "oskey"} and v}
        kmi = km.keymap_items.new("angelo.studio_command_palette", chord["type"], chord["value"], **mods)
        _KEYMAPS.append((km, kmi))
        added.append((km, kmi))
    return added


def unregister_keymaps():
    """Remove any Studio Command Palette keymap items registered by this module."""
    for km, kmi in list(_KEYMAPS):
        try:
            km.keymap_items.remove(kmi)
        except Exception:
            pass
    _KEYMAPS.clear()


def _clipboard_text():
    try:
        import bpy
        wm = getattr(getattr(bpy, "context", None), "window_manager", None)
        return str(getattr(wm, "clipboard", "") or "")
    except Exception:
        return ""


def card_field_act(fields, action, value):
    """Handle focus/paste/reveal clicks for ``{name: FieldState}`` maps on studio cards."""
    from . import ui_kit_field as field
    if action == "field" and value in fields:
        for key, fs in fields.items():
            fs.editing = (key == value)
            if key == value:
                fs.cursor = None
                fs.error = ""
        return True
    if action == "reveal" and value in fields:
        fields[value].revealed = not fields[value].revealed
        return True
    if action == "paste" and value in fields:
        field.paste(fields[value], _clipboard_text())
        return True
    return False


def card_field_blur(fields):
    """End text editing across all ``FieldState`` entries in ``fields``."""
    for fs in fields.values():
        fs.editing = False


def card_field_key(fields, event):
    """Route a key press to whichever ``FieldState`` in ``fields`` is active."""
    from . import ui_kit_field as field
    for fs in fields.values():
        if fs.editing:
            return field.handle_event(fs, event, _clipboard_text) is not None
    return False


def register():
    global _CLASSES
    import bpy
    if not _CLASSES:
        _CLASSES = (_make_palette_operator(),)
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    register_keymaps()


def unregister():
    import bpy
    unregister_keymaps()
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
