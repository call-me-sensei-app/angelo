# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Journaled, rollback-safe commit and post-verify publication hooks for Angelo v3.3.0."""

import contextlib

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from . import v330_commit_scene_hooks
from .program_transfers import _live_id, _set_settings, _settings


def _resolve_live(stage, live_scene, ref):
    if ref is None:
        return None
    if bpy is not None and isinstance(ref, bpy.types.Object):
        return _live_id(ref, getattr(stage, "_v330_smap", {}))
    if isinstance(ref, int):
        for o in (live_scene.objects if live_scene is not None else ()):
            if int(o.session_uid) == ref:
                return o
        return next((o for o in (bpy.data.objects if bpy is not None else ()) if int(o.session_uid) == ref), None)
    if not isinstance(ref, str):
        return None
    if ref in stage.originals:
        return stage.originals[ref]
    aliases = getattr(getattr(stage, "context", None), "aliases", {}) or {}
    if ref.startswith("$"):
        return aliases.get(ref) or aliases.get(ref.lstrip("$"))
    if ref.startswith("scene:"):
        ref = ref[6:]
    if live_scene is not None and hasattr(live_scene.objects, "get"):
        found = live_scene.objects.get(ref)
        if found is not None:
            return found
    return bpy.data.objects.get(ref) if bpy is not None else None


def _resolve_staged(stage, ref):
    if ref is None or not isinstance(ref, str):
        return None
    if ref in stage.objects:
        return stage.objects[ref]
    aliases = getattr(getattr(stage, "context", None), "aliases", {}) or {}
    if ref.startswith("$"):
        return aliases.get(ref) or aliases.get(ref.lstrip("$"))
    return None


def _gn_entry(mod, sid):
    imap = getattr(getattr(mod, "properties", None), "inputs", None)
    if imap is None:
        return None
    ent = getattr(imap, sid, None)
    if ent is not None:
        return ent
    try:
        return imap[sid] if sid in imap else None
    except Exception:
        return None


def _gn_get(entry, field, default=None):
    if entry is None:
        return default
    if isinstance(entry, dict):
        return entry.get(field, default)
    try:
        if field in entry:
            return entry[field]
    except Exception:
        pass
    if hasattr(entry, field):
        return getattr(entry, field)
    return default


def _gn_set(entry, field, value):
    if isinstance(entry, dict):
        entry[field] = value
        return
    try:
        entry[field] = value
        return
    except Exception:
        pass
    if hasattr(entry, field):
        setattr(entry, field, value)
    else:
        entry[field] = value


def _apply_gn_inputs(stage, live_scene, source_map, undo_journal):
    gn_map = stage.extras.get("v330_gn_inputs") or {}
    for handle, mods in gn_map.items():
        live_obj = _resolve_live(stage, live_scene, handle)
        staged_obj = _resolve_staged(stage, handle)
        if live_obj is None or staged_obj is None:
            continue
        for mod_name, spec in (mods or {}).items():
            lmod, smod = live_obj.modifiers.get(mod_name), staged_obj.modifiers.get(mod_name)
            if lmod is None or smod is None or lmod.type != "NODES":
                continue
            sids = list(spec.get("sids") or ()) if isinstance(spec, dict) else list(spec or ())
            toggles = (spec.get("toggles") or {}) if isinstance(spec, dict) else {}
            simap = getattr(getattr(smod, "properties", None), "inputs", None)
            if not sids and simap is not None and hasattr(simap, "keys"):
                sids = list(simap.keys())
            for sid in sids:
                lent, sent = _gn_entry(lmod, sid), _gn_entry(smod, sid)
                if lent is not None and sent is not None:
                    raw_val = _gn_get(sent, "value")
                    if hasattr(raw_val, "to_list"):
                        raw_val = tuple(raw_val.to_list())
                    elif isinstance(raw_val, (list, tuple)):
                        raw_val = tuple(raw_val)
                    mapped = _live_id(raw_val, source_map)
                    prev = _gn_get(lent, "value")
                    if hasattr(prev, "to_list"):
                        prev = tuple(prev.to_list())
                    elif isinstance(prev, (list, tuple)):
                        prev = tuple(prev)
                    _gn_set(lent, "value", mapped)
                    undo_journal.append(lambda e=lent, p=prev: _gn_set(e, "value", p))
                elif sid in smod:
                    mapped = _live_id(smod[sid], source_map)
                    had, prev = sid in lmod, lmod.get(sid)
                    lmod[sid] = mapped
                    def _rb_id(m=lmod, s=sid, h=had, p=prev):
                        if h: m[s] = p
                        elif s in m: del m[s]
                    undo_journal.append(_rb_id)
            for sid, attr_val in toggles.items():
                lent, sent = _gn_entry(lmod, sid), _gn_entry(smod, sid)
                if lent is not None:
                    prev_t, prev_a = _gn_get(lent, "type", 1), _gn_get(lent, "attribute_name", "")
                    new_t = _gn_get(sent, "type", 2 if attr_val else 1) if sent is not None else (2 if attr_val else 1)
                    try:
                        _gn_set(lent, "type", new_t)
                    except TypeError:
                        _gn_set(lent, "type", "ATTRIBUTE" if attr_val else "VALUE")
                    if isinstance(attr_val, str) and attr_val:
                        _gn_set(lent, "attribute_name", attr_val)
                    def _rb_tog(e=lent, pt=prev_t, pa=prev_a):
                        with contextlib.suppress(TypeError, AttributeError): _gn_set(e, "type", pt)
                        with contextlib.suppress(TypeError, AttributeError): _gn_set(e, "attribute_name", pa)
                    undo_journal.append(_rb_tog)
            live_obj.update_tag()


def _apply_pose_constraints(stage, live_scene, source_map, undo_journal):
    pc_map = stage.extras.get("v330_pose_constraints") or {}
    for handle, bone_names in pc_map.items():
        live_obj, staged_obj = _resolve_live(stage, live_scene, handle), _resolve_staged(stage, handle)
        if live_obj is None or staged_obj is None or live_obj.pose is None or staged_obj.pose is None:
            continue
        names = list(dict.fromkeys(bone_names)) if bone_names else [b.name for b in staged_obj.pose.bones]
        if live_obj == staged_obj:
            for bname in names:
                pb = live_obj.pose.bones.get(bname)
                if pb is not None:
                    for con in pb.constraints:
                        _set_settings(con, _settings(con), source_map)
            continue
        for bname in names:
            lpb, spb = live_obj.pose.bones.get(bname), staged_obj.pose.bones.get(bname)
            if lpb is None or spb is None:
                continue
            before = [(c.name, c.type, _settings(c)) for c in lpb.constraints]
            def _rb_pc(pb=lpb, snap=before):
                for c in list(pb.constraints): pb.constraints.remove(c)
                for cname, ctype, cset in snap:
                    nc = pb.constraints.new(ctype); nc.name = cname; _set_settings(nc, cset, {})
            undo_journal.append(_rb_pc)
            wanted_types = {c.name: c.type for c in spb.constraints}
            for lc in list(lpb.constraints):
                if lc.name not in wanted_types or lc.type != wanted_types[lc.name]:
                    lpb.constraints.remove(lc)
            for sc in spb.constraints:
                lc = lpb.constraints.get(sc.name) or lpb.constraints.new(sc.type)
                lc.name = sc.name
                _set_settings(lc, _settings(sc), source_map)
            for idx, sc in enumerate(spb.constraints):
                cur_names = [c.name for c in lpb.constraints]
                if sc.name in cur_names and cur_names.index(sc.name) != idx:
                    lpb.constraints.move(cur_names.index(sc.name), idx)


def _snapshot_fmodifiers(*a, **kw):
    from . import v330_driver_commit
    return v330_driver_commit._snapshot_fmodifiers(*a, **kw)


def _restore_fmodifiers(*a, **kw):
    from . import v330_driver_commit
    return v330_driver_commit._restore_fmodifiers(*a, **kw)


def _snapshot_drivers(*a, **kw):
    from . import v330_driver_commit
    return v330_driver_commit._snapshot_drivers(*a, **kw)


def _restore_drivers(*a, **kw):
    from . import v330_driver_commit
    return v330_driver_commit._restore_drivers(*a, **kw)


def _apply_drivers(stage, live_scene, source_map, undo_journal, field_journal=None):
    from . import v330_driver_commit
    prev_smap = getattr(stage, "_v330_smap", None)
    stage._v330_smap = source_map
    try:
        return v330_driver_commit.apply_drivers(stage, getattr(stage, "originals", None), live_scene, undo_journal, field_journal)
    finally:
        if prev_smap is None:
            if hasattr(stage, "_v330_smap"):
                delattr(stage, "_v330_smap")
        else:
            stage._v330_smap = prev_smap


def _apply_compositor(stage, live_scene, field_journal, keep_roots):
    comp_meta = stage.extras.get("v330_compositor")
    if not comp_meta:
        return
    if isinstance(comp_meta, dict):
        staged_tree = comp_meta.get("tree")
        eff_idx = comp_meta.get("effect_index")
    else:
        staged_tree = getattr(stage.scene, "compositing_node_group", None)
        eff_idx = None
    if staged_tree is None:
        return
    from .program_object_clones import MATERIAL_SOURCE
    if MATERIAL_SOURCE in staged_tree.keys():
        del staged_tree[MATERIAL_SOURCE]
    effects = getattr(live_scene, "compositor_effects", None)
    if effects is not None:
        if eff_idx is not None and 0 <= int(eff_idx) < len(effects):
            target_eff = effects[int(eff_idx)]
            prev_ng = getattr(target_eff, "node_group", None)
            field_journal.append((target_eff, "node_group", prev_ng))
            target_eff.node_group = staged_tree
            keep_roots.append(staged_tree)
            return
        if len(effects) > 0:
            active_idx = int(getattr(effects, "active_index", 0) or 0)
            target_eff = effects[active_idx] if 0 <= active_idx < len(effects) else effects[0]
            prev_ng = getattr(target_eff, "node_group", None)
            field_journal.append((target_eff, "node_group", prev_ng))
            target_eff.node_group = staged_tree
            keep_roots.append(staged_tree)
            return
    prev = getattr(live_scene, "compositing_node_group", None)
    field_journal.append((live_scene, "compositing_node_group", prev))
    live_scene.compositing_node_group = staged_tree
    keep_roots.append(staged_tree)


def _apply_keep_images(stage, field_journal, keep_roots):
    stage_scene = getattr(stage, "scene", None)
    seen = set()
    for ref in stage.extras.get("v330_keep_images") or ():
        if bpy is not None and isinstance(ref, bpy.types.Image):
            img = ref
        elif isinstance(ref, str) and stage_scene is not None and ref in stage_scene:
            cand = stage_scene[ref]
            img = cand if (bpy is None or isinstance(cand, bpy.types.Image)) else None
        elif isinstance(ref, int) and bpy is not None:
            img = next((i for i in bpy.data.images if int(i.session_uid) == ref), None)
        else:
            img = bpy.data.images.get(str(ref)) if bpy is not None else None
        if img is None:
            continue
        key = int(getattr(img, "session_uid", id(img)))
        if key not in seen:
            seen.add(key)
            if field_journal is not None:
                field_journal.append((img, "use_fake_user", bool(getattr(img, "use_fake_user", False))))
            img.use_fake_user = True
        if keep_roots is not None and img not in keep_roots:
            keep_roots.append(img)


def _apply_live_kit_gn(stage, live_scene, source_map, undo_journal, keep_roots):
    items = stage.extras.get("v330_live_kit_gn") or ()
    if not items or bpy is None:
        return
    from .generate_kit_gn import attach_live_gn_modifier
    for item in items:
        live_obj = _resolve_live(stage, live_scene, item.get("target"))
        if live_obj is None:
            continue
        resolved_refs = {}
        for rk, rh in (item.get("ref_handles") or {}).items():
            ro = _resolve_live(stage, live_scene, rh)
            if ro is not None:
                resolved_refs[rk] = ro
        info = attach_live_gn_modifier(
            None, live_obj, item["generator"], item.get("params") or {},
            seed=int(item.get("seed", 42)), resolved_refs=resolved_refs,
        )
        mod = live_obj.modifiers.get(info["modifier"])
        tree = getattr(mod, "node_group", None) if mod is not None else None
        if tree is not None:
            keep_roots.append(tree)
        def _rb_kit_gn(o=live_obj, mn=info["modifier"], ng=tree):
            m = o.modifiers.get(mn)
            if m is not None:
                o.modifiers.remove(m)
            if ng is not None and ng.name in bpy.data.node_groups and ng.users == 0:
                bpy.data.node_groups.remove(ng)
        undo_journal.append(_rb_kit_gn)
        live_obj.update_tag()


def apply(stage, live_scene, source_map, field_journal, undo_journal, keep_roots):
    """Apply all in-memory journaled v3.3.0 commit effects (disk publication runs later in ``publish``)."""
    ex = getattr(stage, "extras", None) or {}
    if not any(k.startswith("v330_") for k in ex):
        return
    stage._v330_smap = source_map
    try:
        _apply_live_kit_gn(stage, live_scene, source_map, undo_journal, keep_roots)
        _apply_gn_inputs(stage, live_scene, source_map, undo_journal)
        _apply_pose_constraints(stage, live_scene, source_map, undo_journal)
        from . import v330_driver_commit
        v330_driver_commit.apply_drivers(stage, getattr(stage, "originals", None), live_scene, undo_journal, field_journal)
        _apply_compositor(stage, live_scene, field_journal, keep_roots)
        v330_commit_scene_hooks.apply_scene_and_assembly(
            stage, live_scene, source_map, field_journal, undo_journal, keep_roots, _resolve_live)
        if (
            ex.get("v330_fracture_keep_handles")
            or ex.get("v330_fracture_materials")
            or ex.get("v330_fracture_manual_handles")
            or ex.get("v330_fracture_bakes")
        ):
            from .fracture_damage_ops import commit_v330_fracture_effects
            commit_v330_fracture_effects(stage, live_scene, _resolve_live, field_journal, undo_journal, keep_roots)
        if ex.get("v330_motion_timelines") or ex.get("v330_motion_apply_action"):
            from .motion_studio_v330_ops import commit_v330_motion_effects
            commit_v330_motion_effects(stage, live_scene, _resolve_live, field_journal, undo_journal, keep_roots)
        if ex.get("v330_character_commits"):
            from .v330_character_commit import commit_v330_character_effects
            commit_v330_character_effects(stage, live_scene, _resolve_live, field_journal, undo_journal, keep_roots)
        if ex.get("v330_hair_card_commits"):
            from .hair_card_build import commit_v330_hair_card_effects
            commit_v330_hair_card_effects(stage, live_scene, _resolve_live, field_journal, undo_journal, keep_roots)
        if ex.get("v330_hair_panel_commits") or ex.get("v330_hair_panel_deletes"):
            from .hair_panel_workflow_ops import commit_v410_hair_panel_effects
            commit_v410_hair_panel_effects(
                stage, live_scene, _resolve_live, _resolve_staged, field_journal, undo_journal, keep_roots
            )
        _apply_keep_images(stage, field_journal, keep_roots)
    finally:
        if hasattr(stage, "_v330_smap"):
            delattr(stage, "_v330_smap")


def publish(stage, originals, live_scene, view_layer, disk_journal, field_journal, keep_roots=None):
    """Publish deferred disk side-effects (``asset_export``, ``texture_bake``) strictly AFTER ``verify_live``."""
    ex = getattr(stage, "extras", None) or {}
    if ex.get("v330_pending_exports"):
        from .v330_asset_io_commit import publish_asset_exports
        publish_asset_exports(stage, originals, live_scene, view_layer, disk_journal)
    if ex.get("v330_pending_image_saves"):
        from .v330_texture_bake_ops import publish_texture_bake_saves
        publish_texture_bake_saves(stage, live_scene, disk_journal, field_journal=field_journal, keep_roots=keep_roots)
    if ex.get("v330_pending_groom_abcs") or ex.get("v330_pending_groom_xgens") or ex.get("v330_pending_gltf_sanitizes"):
        from .v330_character_commit import publish_character_exports
        publish_character_exports(stage, live_scene, disk_journal)
    if ex.get("v330_hair_card_renders"):
        from .hair_card_build import publish_v330_hair_card_renders
        publish_v330_hair_card_renders(stage, live_scene, _resolve_live, disk_journal)
    if ex.get("v400_hair_turnaround_renders"):
        from .hair_multiview_program import publish_turnaround_compares
        publish_turnaround_compares(stage, live_scene, view_layer, _resolve_live, disk_journal)
    if live_scene is not None and getattr(live_scene, "camera", None) is None:
        from . import stage_new_objects
        new_cam = next((o for o in stage_new_objects.new_objects(stage) if getattr(o, "type", None) == "CAMERA"), None)
        if new_cam is not None:
            live_scene.camera = new_cam
            stage.extras["_v330_scene_camera_auto_activated"] = True


def rollback_disk(disk_journal):
    """Run every registered disk rollback closure in reverse order, returning any error strings."""
    errors = []
    for undo_fn in reversed(list(disk_journal or ())):
        try:
            undo_fn()
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
    if isinstance(disk_journal, list):
        disk_journal.clear()
    return errors
