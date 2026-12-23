# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Bidirectional Live-Link sync helpers for Unreal Engine (scoped to linked asset actors + Undo)."""

import time
import unreal

_LAST_XFORMS = {}
_SUPPRESS_UNTIL = {}
_ORIG_MAT_NAMES = {}   # (id(comp), slot_idx) -> original material name (survives MID rename!)
_POLL_ACCUM = 0.0


def linked_actors(linked_package):
    """Return only level actors referencing the currently linked Angelo asset package."""
    if not linked_package:
        return []
    try:
        actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
    except Exception:
        return []
    matched = []
    for actor in actors:
        found = False
        for comp in actor.get_components_by_class(unreal.StaticMeshComponent):
            sm = getattr(comp, "static_mesh", None)
            if sm and sm.get_outermost().get_name() == linked_package:
                found = True
                break
        if not found:
            for comp in actor.get_components_by_class(unreal.SkeletalMeshComponent):
                sk = comp.get_skeletal_mesh_asset() if hasattr(comp, "get_skeletal_mesh_asset") else None
                if sk and sk.get_outermost().get_name() == linked_package:
                    found = True
                    break
        if found:
            matched.append(actor)
    return matched


def poll_outbound_edits(delta, linked_package, client, push_fn):
    global _POLL_ACCUM
    _POLL_ACCUM += float(delta or 0.0)
    if _POLL_ACCUM < 0.1:
        return
    _POLL_ACCUM = 0.0
    if not linked_package or client is None or not client.is_ready():
        _LAST_XFORMS.clear()
        return
    now = time.monotonic()
    seen = set()
    for actor in linked_actors(linked_package):
        label = actor.get_actor_label()
        seen.add(label)
        loc = actor.get_actor_location()
        rot = actor.get_actor_rotation().quaternion()
        scl = actor.get_actor_scale3d()
        sig = (
            round(float(loc.x), 3), round(float(loc.y), 3), round(float(loc.z), 3),
            round(float(rot.x), 4), round(float(rot.y), 4), round(float(rot.z), 4), round(float(rot.w), 4),
            round(float(scl.x), 4), round(float(scl.y), 4), round(float(scl.z), 4),
        )
        if _SUPPRESS_UNTIL.get(label, 0.0) > now:
            _LAST_XFORMS[label] = sig
            continue
        prev = _LAST_XFORMS.get(label)
        if prev is not None and prev != sig:
            _LAST_XFORMS[label] = sig
            push_fn(actor)
        else:
            _LAST_XFORMS[label] = sig
    for k in list(_LAST_XFORMS):
        if k not in seen:
            _LAST_XFORMS.pop(k, None)


def apply_material_params(mat_entries, linked_package):
    """Apply live PBR parameters first to visible AngeloLinkLive previews, falling back to durable MIDs."""
    from . import live
    if not mat_entries:
        return 0
    mat_map = {}
    for m in mat_entries:
        if isinstance(m, dict) and (m.get("material") or m.get("name")):
            mat_map[str(m.get("material") or m.get("name"))] = m.get("parameters") or {}
    if not mat_map:
        return 0
    patched = 0
    if live.available():
        for mname, params in mat_map.items():
            patched += live.set_preview_material_params(mname, params)
        if patched > 0:
            return patched
    for actor in linked_actors(linked_package):
        for comp in actor.get_components_by_class(unreal.MeshComponent):
            for idx in range(comp.get_num_materials()):
                mat = comp.get_material(idx)
                if mat is None:
                    continue
                slot_key = (id(comp), idx)
                orig_name = _ORIG_MAT_NAMES.get(slot_key)
                if orig_name is None:
                    orig_name = mat.get_name()
                    _ORIG_MAT_NAMES[slot_key] = orig_name
                if orig_name not in mat_map:
                    continue
                dmi = mat if isinstance(mat, unreal.MaterialInstanceDynamic) else comp.create_dynamic_material_instance(idx, mat)
                if dmi is None:
                    continue
                params = mat_map[orig_name]
                for key, ue_name in (("roughness", "Roughness"), ("metallic", "Metallic"),
                                     ("coat_weight", "ClearCoat"), ("coat_roughness", "ClearCoatRoughness"),
                                     ("specular_ior_level", "Specular"), ("alpha", "Opacity"),
                                     ("subsurface_weight", "Subsurface"), ("specular_anisotropy", "Anisotropy"),
                                     ("emission_strength", "EmissiveStrength")):
                    if key in params:
                        dmi.set_scalar_parameter_value(ue_name, float(params[key]))
                bc = params.get("base_color")
                if isinstance(bc, list) and len(bc) >= 3:
                    col = unreal.LinearColor(float(bc[0]), float(bc[1]), float(bc[2]), float(bc[3]) if len(bc) > 3 else 1.0)
                    dmi.set_vector_parameter_value("BaseColor", col)
                    dmi.set_vector_parameter_value("Color", col)
                em = params.get("emission_color")
                if isinstance(em, list) and len(em) >= 3:
                    dmi.set_vector_parameter_value("EmissiveColor", unreal.LinearColor(float(em[0]), float(em[1]), float(em[2]), 1.0))
                patched += 1
    return patched


def apply_scene_delta(header, linked_package):
    """Apply live bidirectional transform & material deltas strictly to linked asset actors inside one Undo transaction."""
    if not linked_package:
        return
    try:
        mat_entries = header.get("materials") or ()
        if mat_entries:
            apply_material_params(mat_entries, linked_package)
        actors = linked_actors(linked_package)
        if not actors:
            return
        by_label = {a.get_actor_label(): a for a in actors}
        now = time.monotonic()
        with unreal.ScopedEditorTransaction("Angelo Live Sync"):
            for item in header.get("transforms") or ():
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name", ""))
                actor = by_label.get(name)
                if actor is None:
                    continue
                _SUPPRESS_UNTIL[name] = now + 0.4
                loc = item.get("location")
                if isinstance(loc, list) and len(loc) == 3:
                    actor.set_actor_location(unreal.Vector(float(loc[0]), float(loc[1]), float(loc[2])), False, False)
                q = item.get("rotation_quat")
                if isinstance(q, list) and len(q) == 4:
                    actor.set_actor_rotation(unreal.Quat(float(q[0]), float(q[1]), float(q[2]), float(q[3])).rotator(), False)
                sc = item.get("scale")
                if isinstance(sc, list) and len(sc) == 3:
                    actor.set_actor_scale3d(unreal.Vector(float(sc[0]), float(sc[1]), float(sc[2])))
                if "visible" in item and isinstance(item["visible"], bool):
                    actor.set_is_temporarily_hidden_in_editor(not item["visible"])
    except Exception:
        pass
