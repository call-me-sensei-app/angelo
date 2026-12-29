# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Startup project-folder validation, persistence, and write-root confinement sync (no ``bpy`` at import).

Pure-Python backend for ``places_card``: validates the four startup folders against
``write_roots_policy``, persists ``places.json``, updates Blender's render output preference when
available, adopts writable roots with ``owned_paths``, and publishes recursive ``grant`` roots to
``write_roots`` while keeping Reference folders read-only.
"""

import os
import sys
from pathlib import Path

from . import fixed_folders, grant_guard, owned_paths, studio_state, write_roots, write_roots_policy as policy
from .ui_text import iface_, n_, rpt_

STATE_FILE = "places.json"
PLACE_KEYS = ("working", "renders", "exports", "references")
WRITABLE_KEYS = ("working", "renders", "exports")
READ_ONLY_KEYS = ("references",)

ROLE_TITLES = {
    "working": n_("Working Files & Models"),
    "renders": n_("Renders"),
    "exports": n_("Exports"),
    "references": n_("References"),
}
ROLE_HINTS = {
    "working": n_("Project .blend files, models and working edits (writable)"),
    "renders": n_("Still frames, animation renders and passes (writable)"),
    "exports": n_("Game engine, glTF, USD and FBX exports (writable)"),
    "references": n_("Reference images and moodboards (read-only)"),
}
ROLE_SUBDIRS = {
    "working": "Working",
    "renders": "Renders",
    "exports": "Exports",
    "references": "References",
}

ERR_EMPTY = n_("Choose a folder for {role}.")
ERR_RELATIVE = n_("Choose an absolute folder path for {role}.")
ERR_HIDDEN_OR_CONFIG = n_("Angelo cannot approve system, config or hidden folders for {role}. Choose a project folder instead.")
ERR_TOO_BROAD = n_("That folder is too broad for {role}. Choose a project subfolder instead of your home folder or a whole drive.")
ERR_INVALID = n_("Choose a valid folder path for {role}.")

_ACTIVE_PLACES = None      # {"working", "renders", "exports", "references"} once configured/applied in this session.
_DISK_CACHE = (None, None, None)  # (path_str, stat_key_or_None, raw_json_dict)


def _pathmod(platform=None):
    return policy._pathmod(policy._platform(platform))


def _default_documents(home=None, environ=None, platform=None):
    plat = policy._platform(platform)
    pm = _pathmod(plat)
    env = os.environ if environ is None else environ
    base_home = str(home) if home is not None else os.path.expanduser("~")
    if plat not in ("darwin", "win32"):
        xdg_docs = env.get("XDG_DOCUMENTS_DIR", "")
        if xdg_docs and pm.isabs(xdg_docs):
            return xdg_docs
    return pm.join(base_home, "Documents")


def default_places_paths(*, home=None, environ=None, platform=None, root=None):
    """Sensible cross-platform default paths for the four startup project folders."""
    plat = policy._platform(platform)
    pm = _pathmod(plat)
    if root is not None:
        base = pm.normpath(str(root))
    else:
        base = pm.join(_default_documents(home=home, environ=environ, platform=plat), "Angelo Projects")
    return {role: pm.normpath(pm.join(base, ROLE_SUBDIRS[role])) for role in PLACE_KEYS}


def _expand_user(raw, home=None, platform=None):
    text = str(raw or "").strip()
    if not text:
        return ""
    plat = policy._platform(platform)
    pm = _pathmod(plat)
    if text == "~" or text.startswith("~/") or (plat == "win32" and text.startswith("~\\")):
        base_home = str(home) if home is not None else os.path.expanduser("~")
        tail = text[2:] if len(text) > 1 else ""
        return pm.join(base_home, tail) if tail else base_home
    return text


def validate_place_path(role, raw_path, *, home=None, environ=None, platform=None, temp_dirs=()):
    """Validate one folder path for ``role`` against Angelo's write-root base policy.

    Returns ``(normalized_path, None)`` when approved, or ``(None, (template, fields))`` when refused.
    """
    if role not in ROLE_TITLES:
        return None, (ERR_INVALID, {"role": str(role)})
    role_title = ROLE_TITLES[role]
    if raw_path is None:
        return None, (ERR_EMPTY, {"role": role_title})
    try:
        text = os.fspath(raw_path)
    except TypeError:
        return None, (ERR_INVALID, {"role": role_title})
    if not isinstance(text, str) or "\0" in text:
        return None, (ERR_INVALID, {"role": role_title})
    cleaned = _expand_user(text, home=home, platform=platform)
    if not cleaned:
        return None, (ERR_EMPTY, {"role": role_title})
    plat = policy._platform(platform)
    pm = _pathmod(plat)
    if not pm.isabs(cleaned):
        return None, (ERR_RELATIVE, {"role": role_title})
    norm = pm.normpath(cleaned)
    pctx = policy.make_policy_context(home=home, environ=environ, platform=plat, temp_dirs=temp_dirs)
    # Inspect the spelled path before realpath resolution so symlinks or hidden hops never slip through.
    if policy.has_raw_hidden_component(cleaned, plat) or policy.is_hidden_or_config_base(cleaned, ctx=pctx):
        return None, (ERR_HIDDEN_OR_CONFIG, {"role": role_title})
    resolved = os.path.realpath(norm) if plat == sys.platform else norm
    classification = policy.base_classification(resolved, ctx=pctx, already_real=True)
    if classification in ("hidden", "config"):
        return None, (ERR_HIDDEN_OR_CONFIG, {"role": role_title})
    if classification == "broad":
        return None, (ERR_TOO_BROAD, {"role": role_title})
    return resolved, None


def validate_places(places, *, home=None, environ=None, platform=None, temp_dirs=()):
    """Validate all four project folder paths; returns ``(cleaned_dict, errors)``."""
    cleaned, errors = {}, []
    source = places if isinstance(places, dict) else {}
    for role in PLACE_KEYS:
        resolved, error = validate_place_path(
            role, source.get(role), home=home, environ=environ, platform=platform, temp_dirs=temp_dirs,
        )
        if error is not None:
            errors.append((role, error[0], error[1]))
        else:
            cleaned[role] = resolved
    return cleaned, errors


def format_error(template, fields, *, report=False):
    rendered = {
        key: iface_(value) if key == "role" and value in ROLE_TITLES.values() else value
        for key, value in fields.items()
    }
    return rpt_(template, **rendered) if report else iface_(template, **rendered)


_format_error = format_error


def places_config_path(state_dir=None, *, create=True):
    """Location of Angelo's persisted startup places file (``places.json``)."""
    if state_dir is not None:
        return Path(state_dir) / STATE_FILE
    ui = sys.modules.get(f"{__package__}.ui")
    getter = getattr(ui, "state_directory", None) if ui is not None else None
    if callable(getter):
        try:
            try:
                base = getter(create=create)
            except TypeError:
                base = getter()
            if base:
                return Path(base) / STATE_FILE
        except Exception:  # noqa: BLE001 - outside Blender or before state_dir init: fall back to app data dir.
            pass
    from . import storage
    return storage.data_directory() / STATE_FILE


def _read_places_json(path):
    global _DISK_CACHE
    key = str(path)
    try:
        st = os.stat(path)
        stat_key = (st.st_mtime_ns, st.st_size)
    except OSError:
        stat_key = None
    if _DISK_CACHE[0] == key and _DISK_CACHE[1] == stat_key:
        return _DISK_CACHE[2]
    raw = {} if stat_key is None else studio_state.read_json(path, {})
    _DISK_CACHE = (key, stat_key, raw)
    return raw


def load_places(*, state_dir=None, defaults=True, home=None, environ=None, platform=None):
    """Read saved startup places configuration; fills missing keys with defaults when ``defaults=True``."""
    raw = _read_places_json(places_config_path(state_dir, create=False))
    saved = raw.get("places") if isinstance(raw, dict) and isinstance(raw.get("places"), dict) else {}
    configured = bool(isinstance(raw, dict) and raw.get("configured") is True)
    fallback = default_places_paths(home=home, environ=environ, platform=platform) if defaults else {}
    merged = {}
    for role in PLACE_KEYS:
        value = saved.get(role)
        if isinstance(value, str) and value.strip():
            merged[role] = value.strip()
        elif role in fallback:
            merged[role] = fallback[role]
        else:
            merged[role] = ""
    configured = configured and all(bool(saved.get(role)) for role in PLACE_KEYS)
    return {"configured": configured, "places": merged, "writable_keys": WRITABLE_KEYS}


def places_configured(*, state_dir=None):
    """True once the artist has saved valid approved project folders."""
    return bool(load_places(state_dir=state_dir, defaults=False)["configured"])


def approved_places(*, state_dir=None):
    """Current approved project folders dict (or ``None`` if not configured yet)."""
    if state_dir is None and _ACTIVE_PLACES is not None:
        return dict(_ACTIVE_PLACES)
    state = load_places(state_dir=state_dir, defaults=False)
    return dict(state["places"]) if state["configured"] else None


def approved_write_roots(*, state_dir=None):
    """Tuple of approved writable folder paths (Working, Renders, Exports)."""
    places = approved_places(state_dir=state_dir)
    if not places:
        return ()
    return tuple(places[role] for role in WRITABLE_KEYS if places.get(role))


def place_for(role, *, state_dir=None, default=True):
    """Approved path for ``role`` (``working``, ``renders``, ``exports``, or ``references``)."""
    if role not in PLACE_KEYS:
        raise ValueError("Unknown project place role: " + str(role))  # i18n: internal API misuse
    places = approved_places(state_dir=state_dir)
    if places and places.get(role):
        return places[role]
    return default_places_paths()[role] if default else None


def is_approved_write_path(path, *, places=None, state_dir=None, platform=None):
    """True when ``path`` sits inside an approved writable folder (never References or outside folders)."""
    try:
        raw = os.fspath(path)
    except TypeError:
        return False
    if not isinstance(raw, str) or not raw.strip() or "\0" in raw:
        return False
    plat = policy._platform(platform)
    active = places if places is not None else approved_places(state_dir=state_dir)
    if not active:
        return False
    if policy.has_raw_hidden_component(raw, plat):
        return False
    resolved = os.path.realpath(raw) if plat == sys.platform else _pathmod(plat).normpath(raw)
    target_key = policy._norm_key(resolved, plat)
    writable = [active[role] for role in WRITABLE_KEYS if active.get(role)]
    if not writable:
        return False
    for folder in writable:
        root_real = os.path.realpath(folder) if plat == sys.platform else _pathmod(plat).normpath(folder)
        root_key = policy._norm_key(root_real, plat)
        if policy._within_key(target_key, root_key, plat):
            rel = _pathmod(plat).relpath(resolved, root_real)
            sep = policy._sep(plat)
            rel_parts = [] if rel in (".", "") else [part for part in rel.split(sep) if part not in ("", ".")]
            if policy.inner_rule_refusal(
                rel_parts, resolved, root_path=root_real, raw_path=raw, windows=(plat == "win32"),
            ) is not None:
                return False
            return True
    return False


def _sync_blender_preferences(bpy_mod, cleaned):
    if bpy_mod is None:
        return
    ctx = getattr(bpy_mod, "context", None)
    prefs = getattr(ctx, "preferences", None) if ctx is not None else None
    filepaths = getattr(prefs, "filepaths", None) if prefs is not None else None
    if filepaths is None:
        return
    if hasattr(filepaths, "render_output_directory"):
        try:
            filepaths.render_output_directory = cleaned["renders"]
        except (AttributeError, TypeError, ValueError):
            pass


def _publish_approved_write_roots(cleaned, *, bpy_module=None, grants_store=None, chat_id=None,
                                  home=None, environ=None, platform=None):
    plat = policy._platform(platform)
    bpy_mod = write_roots._bpy_or_none(bpy_module)
    temps = write_roots._temp_dirs(bpy_mod) if plat == sys.platform else (policy._TEMP,)
    kw = dict(home=home, environ=environ, platform=plat, temp_dirs=temps)
    pctx = policy.make_policy_context(**kw)
    shared = list(write_roots.collect_shared(bpy=bpy_mod, home=home, environ=environ, platform=plat))
    approved_entries = []
    for role in WRITABLE_KEYS:
        entry = write_roots._make_root("grant", cleaned[role], True, **kw, ctx=pctx)
        if entry is not None:
            approved_entries.append(entry)
    merged = write_roots._dedupe_roots(shared + approved_entries, plat)
    write_roots._publish("", merged, force=True)
    if grants_store is not None and chat_id and callable(getattr(grants_store, "grant_write", None)):
        for role in WRITABLE_KEYS:
            try:
                grants_store.grant_write(chat_id, cleaned[role], recursive=True)
            except (OSError, ValueError, PermissionError):
                pass
        write_roots.on_grant_change(chat_id, grants_store=grants_store, bpy=bpy_mod)
    return merged


def apply_approved_places(places, *, state_dir=None, bpy_module=None, create_dirs=True, publish_roots=True,
                          register_owned=True, grants_store=None, chat_id=None, home=None, environ=None,
                          platform=None):
    """Validate, create, persist, and register approved project folders for agent write confinement."""
    global _ACTIVE_PLACES
    plat = policy._platform(platform)
    bpy_mod = write_roots._bpy_or_none(bpy_module)
    temps = write_roots._temp_dirs(bpy_mod) if plat == sys.platform else (policy._TEMP,)
    cleaned, errors = validate_places(places, home=home, environ=environ, platform=plat, temp_dirs=temps)
    if errors:
        _role, template, fields = errors[0]
        raise ValueError(format_error(template, fields))
    if create_dirs and plat == sys.platform:
        for role in PLACE_KEYS:
            os.makedirs(cleaned[role], exist_ok=True)
        cleaned = {role: os.path.realpath(cleaned[role]) for role in PLACE_KEYS}
    cfg_path = places_config_path(state_dir)
    payload = {
        "version": 1,
        "configured": True,
        "places": dict(cleaned),
        "writable_keys": list(WRITABLE_KEYS),
    }
    studio_state.atomic_json(cfg_path, payload)
    _ACTIVE_PLACES = dict(cleaned)
    _sync_blender_preferences(bpy_mod, cleaned)
    if register_owned:
        for role in WRITABLE_KEYS:
            owned_paths.adopt(cleaned[role])
            fixed_folders.register(cleaned[role])
    published = ()
    if publish_roots:
        published = _publish_approved_write_roots(
            cleaned, bpy_module=bpy_mod, grants_store=grants_store, chat_id=chat_id,
            home=home, environ=environ, platform=plat,
        )
    return {
        "configured": True,
        "places": dict(cleaned),
        "writable_roots": tuple(cleaned[role] for role in WRITABLE_KEYS),
        "read_only_roots": tuple(cleaned[role] for role in READ_ONLY_KEYS),
        "published_roots": published,
        "config_path": str(cfg_path),
    }


def sync_saved_places(*, state_dir=None, bpy_module=None):
    """Re-apply persisted approved folders to ``owned_paths`` and ``write_roots`` on startup or file load."""
    state = load_places(state_dir=state_dir, defaults=False)
    if not state["configured"]:
        return None
    if state_dir is None and _ACTIVE_PLACES == state["places"]:
        _sync_blender_preferences(bpy_module, _ACTIVE_PLACES)
        return {
            "configured": True,
            "places": dict(_ACTIVE_PLACES),
            "writable_roots": tuple(_ACTIVE_PLACES[role] for role in WRITABLE_KEYS),
            "read_only_roots": tuple(_ACTIVE_PLACES[role] for role in READ_ONLY_KEYS),
            "published_roots": (),
            "config_path": str(places_config_path(None)),
        }
    try:
        return apply_approved_places(
            state["places"], state_dir=state_dir, bpy_module=bpy_module, create_dirs=False,
            publish_roots=True, register_owned=True,
        )
    except (OSError, ValueError):
        return None


def _reset_for_tests():
    global _ACTIVE_PLACES, _DISK_CACHE
    _ACTIVE_PLACES = None
    _DISK_CACHE = (None, None, None)


apply_approved_places = grant_guard.entry(apply_approved_places)
