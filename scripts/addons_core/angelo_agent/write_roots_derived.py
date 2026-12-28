# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Person document anchor and stateless live scanners for derived RNA folders and Preferences libraries.

No cached snapshot of derived folders or Preferences libraries is trusted for a main-thread write
decision (no generation counters, no msgbus cache):
* Person document folder is anchored from person open/save only (never an agent open/save or
  checkpoint recovery copy).
* Derived RNA folders and Preferences libraries/defaults are always read directly from CURRENT live
  Blender data (``collect_live_derived``, ``collect_live_preferences``) and re-verified on use
  (``live_source_confirms_folder``).
* Never caches empty scans taken under Blender's ``RestrictBlend``.

No ``bpy`` at import: host-testable with fake Blender objects.
"""

import sys
import threading

from . import write_roots_policy as policy
from . import write_roots_scan as scan
from .write_roots_scan import (  # noqa: F401 - re-exported for write_roots and tests
    ALL_FAMILIES,
    _agent_active,
    _is_script_made_file,
    _is_script_tagged,
    _is_strip_script_tagged,
    _resolve_longest_existing,
    _resolve_rna_folder,
    is_restricted_context,
    is_restricted_data,
)


class DerivedState:
    """Holds only the person document anchor and provides stateless live scanners."""

    def __init__(self):
        self._lock = threading.RLock()
        self.reset()

    def reset(self):
        with self._lock:
            self._person_document_path = ""
            self._person_document_folder = None
            self._anchor_initialized = False
            self._agent_replaced_document = False

    def invalidate_all(self):
        """Clear person document anchor across add-on registration lifetimes."""
        self.reset()

    def person_document_folder(self):
        with self._lock:
            return self._person_document_folder

    def person_document_path(self):
        with self._lock:
            return self._person_document_path

    def anchor_initialized(self):
        with self._lock:
            return self._anchor_initialized

    def agent_replaced_document(self):
        with self._lock:
            return self._agent_replaced_document

    def note_agent_document_load(self):
        """Latch that a confined agent script replaced the open document (OP1-06)."""
        with self._lock:
            self._agent_replaced_document = True
            self._anchor_initialized = True

    def restore_person_document(self, filepath, folder):
        """Atomically restore validated ``(person_document_path, person_document_folder)`` on a boundary fast hit."""
        path = str(filepath or "")
        if folder is not None and not path:
            raise ValueError("Cannot anchor a document folder for an empty filepath")
        with self._lock:
            self._person_document_path = path
            self._person_document_folder = folder
            self._anchor_initialized = True
            self._agent_replaced_document = False

    def record_person_document(self, filepath, *, home=None, environ=None, platform=None, temp_dirs=(),
                               policy_ctx=None):
        """Record the document folder from a person-initiated open or save (NEVER an agent's)."""
        if _agent_active():
            return False
        plat = policy._platform(platform)
        if not filepath:
            with self._lock:
                changed = (self._person_document_folder is not None or bool(self._person_document_path)
                           or self._agent_replaced_document)
                self._person_document_path, self._person_document_folder = "", None
                self._anchor_initialized, self._agent_replaced_document = True, False
                return changed
        if _is_script_made_file(filepath):
            return False
        pm = policy._pathmod(plat)
        raw_parent = pm.dirname(str(filepath))
        parent = pm.dirname(pm.normpath(str(filepath)))
        if not parent:
            return False
        resolved = _resolve_longest_existing(parent, plat)
        pctx = policy_ctx if policy_ctx is not None else policy.make_policy_context(
            home=home, environ=environ, platform=plat, temp_dirs=temp_dirs)
        # RC1-04 & OP1-10: inspect un-dereferenced opened spelling (and intermediate symlink hops) BEFORE realpath!
        if (policy.has_raw_hidden_component(raw_parent, plat)
                or policy.is_hidden_or_config_base(raw_parent, home=home, environ=environ, platform=plat,
                                                   temp_dirs=temp_dirs, ctx=pctx)
                or policy.is_hidden_or_config_base(parent, home=home, environ=environ, platform=plat,
                                                   temp_dirs=temp_dirs, ctx=pctx)
                or policy.is_hidden_or_config_base(resolved, home=home, environ=environ, platform=plat,
                                                   temp_dirs=temp_dirs, ctx=pctx, already_real=True)
                or policy._is_fs_root(policy._norm_key(resolved, plat), plat)):
            resolved = None
        with self._lock:
            changed = (self._person_document_folder != resolved or self._person_document_path != str(filepath)
                       or self._agent_replaced_document)
            self._person_document_path, self._person_document_folder = str(filepath), resolved
            self._anchor_initialized, self._agent_replaced_document = True, False
            return changed

    def _base_filepath(self, bpy_module):
        with self._lock:
            anchored = self._person_document_path
            initialized = self._anchor_initialized
            agent_replaced = self._agent_replaced_document
        if agent_replaced:
            return ""
        if anchored:
            return anchored
        if initialized:
            return ""
        if bpy_module is None or is_restricted_data(bpy_module):
            return ""
        filepath = getattr(bpy_module.data, "filepath", "") or ""
        if filepath and not _is_script_made_file(filepath):
            return str(filepath)
        return ""

    def collect_live_derived(self, bpy_module, *, checker=None, home=None, environ=None, platform=None,
                             temp_dirs=(), policy_ctx=None):
        """Read current live person-authored derived folders from ``bpy.data`` (never cached)."""
        if is_restricted_data(bpy_module):
            return []
        plat = policy._platform(platform)
        base_filepath = self._base_filepath(bpy_module)
        pctx = policy_ctx if policy_ctx is not None else policy.make_policy_context(
            home=home, environ=environ, platform=plat, temp_dirs=temp_dirs)
        seen_raw, folder_cache, seen_keys, folders = set(), {}, set(), []
        for family in ALL_FAMILIES:
            for _source_key, raw, is_dir, entry_base in scan.iter_family_entries(
                    bpy_module, family, checker=checker, base_filepath=base_filepath, platform=plat):
                rkey = (raw, is_dir, entry_base)
                if rkey in seen_raw:
                    continue
                seen_raw.add(rkey)
                folder = _resolve_rna_folder(raw, base_filepath=entry_base, is_dir=is_dir, home=home,
                                             environ=environ, platform=plat, temp_dirs=temp_dirs,
                                             policy_ctx=pctx, folder_cache=folder_cache)
                if folder is None:
                    continue
                fkey = policy._norm_key(folder, plat)
                if fkey not in seen_keys:
                    seen_keys.add(fkey)
                    folders.append(folder)
        return folders

    def collect_live_preferences(self, bpy_module, *, checker=None, home=None, environ=None, platform=None,
                                 temp_dirs=(), policy_ctx=None):
        """Read current live Preferences asset libraries and File Paths defaults (never cached)."""
        if is_restricted_context(bpy_module):
            return [], []
        plat = policy._platform(platform)
        pctx = policy_ctx if policy_ctx is not None else policy.make_policy_context(
            home=home, environ=environ, platform=plat, temp_dirs=temp_dirs)
        folder_cache = {}
        libraries, lib_keys, defaults, def_keys = [], set(), [], set()
        for kind, raw in scan.iter_live_preferences(bpy_module, checker=checker):
            folder = _resolve_rna_folder(raw, is_dir=True, home=home, environ=environ, platform=plat,
                                         temp_dirs=temp_dirs, policy_ctx=pctx, folder_cache=folder_cache)
            if not folder:
                continue
            fkey = policy._norm_key(folder, plat)
            if kind == "library":
                if fkey not in lib_keys:
                    lib_keys.add(fkey)
                    libraries.append(folder)
            elif fkey not in def_keys:
                def_keys.add(fkey)
                defaults.append(folder)
        return libraries, defaults

    def live_source_confirms_folder(self, bpy_module, kind, folder, *, checker=None, home=None, environ=None,
                                    platform=None, temp_dirs=()):
        """Verify directly against CURRENT live sources that a live person-authored source names ``folder``."""
        return _live_source_confirms_folder(
            bpy_module, kind, folder, base_filepath=self._base_filepath(bpy_module), checker=checker,
            home=home, environ=environ, platform=platform, temp_dirs=temp_dirs)


def _live_source_confirms_folder(bpy_module, kind, folder, *, base_filepath="", checker=None,
                                 home=None, environ=None, platform=None, temp_dirs=()):
    """Verify directly against CURRENT live sources that some person-authored source still names ``folder``."""
    if kind not in ("derived", "library") or not folder or bpy_module is None:
        return False
    plat = policy._platform(platform)
    target_key = policy._norm_key(folder, plat)
    target_id = policy.stat_dir_identity(folder) if plat == sys.platform else None
    policy_ctx = None
    seen_raw, seen_folders, folder_cache = set(), set(), {}

    def matches(raw, is_dir, anchor):
        nonlocal policy_ctx
        rkey = (raw, is_dir, anchor)
        if rkey in seen_raw:
            return False
        seen_raw.add(rkey)
        cand = scan._raw_to_folder_candidate(raw, base_filepath=anchor, is_dir=is_dir, home=home, platform=plat)
        if not cand or cand in seen_folders:
            return False
        seen_folders.add(cand)
        if target_id is not None and policy.stat_dir_identity(cand) != target_id:
            return False
        if policy_ctx is None:
            policy_ctx = policy.make_policy_context(home=home, environ=environ, platform=plat, temp_dirs=temp_dirs)
        resolved = _resolve_rna_folder(raw, base_filepath=anchor, is_dir=is_dir, home=home, environ=environ,
                                       platform=plat, temp_dirs=temp_dirs, policy_ctx=policy_ctx,
                                       folder_cache=folder_cache)
        if resolved is None:
            return False
        if policy._norm_key(resolved, plat) == target_key:
            return True
        return target_id is not None and policy.stat_dir_identity(resolved) == target_id

    if kind == "library":
        for pref_kind, raw in scan.iter_live_preferences(bpy_module, checker=checker):
            if pref_kind == "library" and matches(raw, True, ""):
                return True
        return False

    for pref_kind, raw in scan.iter_live_preferences(bpy_module, checker=checker):
        if pref_kind == "derived" and matches(raw, True, ""):
            return True
    if is_restricted_data(bpy_module):
        return False
    for family in ALL_FAMILIES:
        for _skey, raw, is_dir, entry_base in scan.iter_family_entries(
                bpy_module, family, checker=checker, base_filepath=base_filepath, platform=plat):
            if matches(raw, is_dir, entry_base):
                return True
    return False


STATE = DerivedState()
