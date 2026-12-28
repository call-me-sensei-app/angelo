# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Unreal Engine 5.9 ``-AgentEditor`` scene synchronization bridge for Angelo rendering.

Runs inside Unreal Engine's bundled Python (Python 3.11+) when invoked by Angelo's out-of-process render
session via JSON-RPC ``exec`` (``py "<bridge_path>" "<cmd_json_path>"``). Contains no GPL, Blender, or Epic
Engine code.

Managed actors are tagged with ``AngeloRender`` plus role tags (``AngeloRenderMesh``, ``AngeloRenderLight``,
``AngeloRenderWorld``) so repeated syncs replace or update only Angelo-owned actors cleanly.
"""

import json
import os
import sys

TAG_ROOT, TAG_MESH, TAG_LIGHT, TAG_WORLD = "AngeloRender", "AngeloRenderMesh", "AngeloRenderLight", "AngeloRenderWorld"
TAG_OBJ_PREFIX, TAG_LIGHT_PREFIX, TEMP_PACKAGE_PATH = "AngeloObj:", "AngeloLight:", "/Game/AngeloRenderTemp"
_PROJECT_LOOK_CLASSES = ("SkyLight", "SkyAtmosphere", "DirectionalLight", "PostProcessVolume", "ExponentialHeightFog", "VolumetricCloud")
_TEX_BASE = ("BaseColorTexture", "DiffuseTexture", "MainTex", "BaseColor", "Albedo", "BaseColorMap", "ColorTexture")
_TEX_NORMAL = ("NormalMap", "NormalTexture", "Normal", "BumpMap")
_TEX_MASK = ("MaskTexture", "ORMTexture", "MetallicRoughnessTexture", "RoughnessTexture", "SpecMask")
_VEC_TINT = ("Tint", "BaseColor", "BaseColorFactor", "Color", "DiffuseColor")


def _actor_subsystem(unreal):
    getter, cls = getattr(unreal, "get_editor_subsystem", None), getattr(unreal, "EditorActorSubsystem", None)
    return getter(cls) if callable(getter) and cls is not None else getattr(unreal, "EditorLevelLibrary", None)


def _all_actors(unreal):
    sub = _actor_subsystem(unreal)
    fn = getattr(sub, "get_all_level_actors", None) if sub is not None else None
    return list(fn() or ()) if callable(fn) else []


def _destroy_actor(unreal, actor):
    sub = _actor_subsystem(unreal)
    if sub is not None and hasattr(sub, "destroy_actor"): sub.destroy_actor(actor)
    elif hasattr(actor, "destroy_actor"): actor.destroy_actor()


def _spawn_actor(unreal, actor_class, location, rotation):
    sub = _actor_subsystem(unreal)
    if sub is None or not hasattr(sub, "spawn_actor_from_class"): return None
    return sub.spawn_actor_from_class(
        actor_class, unreal.Vector(float(location[0]), float(location[1]), float(location[2])),
        unreal.Rotator(float(rotation[0]), float(rotation[1]), float(rotation[2])),
    )


def _spawn_from_object(unreal, asset, location=(0.0, 0.0, 0.0), rotation=(0.0, 0.0, 0.0)):
    sub = _actor_subsystem(unreal)
    if sub is None or not hasattr(sub, "spawn_actor_from_object"): return None
    return sub.spawn_actor_from_object(
        asset, unreal.Vector(float(location[0]), float(location[1]), float(location[2])),
        unreal.Rotator(float(rotation[0]), float(rotation[1]), float(rotation[2])),
    )


def _has_tag(actor, tag):
    tags = getattr(actor, "tags", None)
    return any(str(t) == tag for t in tags) if tags is not None else False


def _add_tags(actor, *new_tags):
    tags = list(getattr(actor, "tags", ()) or ())
    existing = {str(t) for t in tags}
    for tag in new_tags:
        if tag and tag not in existing:
            tags.append(tag); existing.add(tag)
    if hasattr(actor, "tags"): actor.tags = tags


def _clear_tagged(unreal, tag):
    removed = 0
    for actor in _all_actors(unreal):
        if _has_tag(actor, tag):
            _destroy_actor(unreal, actor); removed += 1
    return removed


def _actor_key(actor):
    return str(actor.get_path_name()) if hasattr(actor, "get_path_name") else (str(actor.get_name()) if hasattr(actor, "get_name") else str(actor))


def _import_glb_scene(unreal, glb_path):
    """Import ``glb_path`` into the active level via Interchange ``import_scene`` so node transforms stay intact."""
    mgr_cls = getattr(unreal, "InterchangeManager", None)
    if mgr_cls is None or not hasattr(mgr_cls, "get_interchange_manager_scripted"): return []
    mgr = mgr_cls.get_interchange_manager_scripted()
    if mgr is None or not hasattr(mgr, "import_scene"): return []
    before_paths = {_actor_key(a) for a in _all_actors(unreal)}
    src = mgr.create_source_data(str(glb_path))
    params = unreal.ImportAssetParameters() if hasattr(unreal, "ImportAssetParameters") else None
    if params is not None:
        if hasattr(params, "is_automated"): params.is_automated = True
        if hasattr(params, "replace_existing"): params.replace_existing = True
    if not mgr.import_scene(TEMP_PACKAGE_PATH, src, params): return []
    return [a for a in _all_actors(unreal) if _actor_key(a) not in before_paths]


def _import_glb_assets(unreal, glb_path):
    """Import ``glb_path`` into ``TEMP_PACKAGE_PATH`` via AssetImportTask (fallback when ``import_scene`` is absent)."""
    imported = []
    task_cls, tools_helpers = getattr(unreal, "AssetImportTask", None), getattr(unreal, "AssetToolsHelpers", None)
    if task_cls is not None and tools_helpers is not None:
        task = task_cls()
        task.filename, task.destination_path, task.destination_name = str(glb_path), TEMP_PACKAGE_PATH, "AngeloScene"
        task.replace_existing, task.automated, task.save = True, True, False
        tools_helpers.get_asset_tools().import_asset_tasks([task])
        for obj_path in list(getattr(task, "imported_object_paths", ()) or ()):
            asset = unreal.EditorAssetLibrary.load_asset(obj_path) if hasattr(unreal, "EditorAssetLibrary") else None
            if asset is not None: imported.append(asset)
    return imported


def _is_mesh_asset(unreal, asset):
    for cls_name in ("StaticMesh", "SkeletalMesh"):
        cls = getattr(unreal, cls_name, None)
        if (cls is not None and isinstance(asset, cls)) or type(asset).__name__ == cls_name:
            return True
    return False


def _set_movable(unreal, comp):
    mob_enum = getattr(unreal, "ComponentMobility", None)
    movable = getattr(mob_enum, "MOVABLE", None) if mob_enum is not None else None
    if comp is not None and movable is not None and hasattr(comp, "set_mobility"):
        try: comp.set_mobility(movable)
        except Exception: pass


def _finish_asset_compilation(unreal):
    sys_lib = getattr(unreal, "SystemLibrary", None)
    if sys_lib is not None and hasattr(sys_lib, "execute_console_command"):
        try: sys_lib.execute_console_command(None, "Editor.AsyncAssetCompilationFinishAll"); return
        except Exception: pass
    mgr_cls = getattr(unreal, "AssetCompilingManager", None)
    if mgr_cls is not None and hasattr(mgr_cls, "get"):
        try:
            mgr = mgr_cls.get()
            if mgr is not None and hasattr(mgr, "finish_all_compilation"): mgr.finish_all_compilation()
        except Exception: pass


def _set_light_common(unreal, comp, spec):
    if comp is None: return
    _set_movable(unreal, comp)
    color = spec.get("color", [1.0, 1.0, 1.0])
    linear_cls = getattr(unreal, "LinearColor", None)
    if linear_cls is not None and hasattr(comp, "set_light_color"):
        comp.set_light_color(linear_cls(float(color[0]), float(color[1]), float(color[2]), 1.0))
    if hasattr(comp, "set_intensity"): comp.set_intensity(float(spec.get("intensity", 10.0)))
    if hasattr(comp, "set_cast_shadows"): comp.set_cast_shadows(bool(spec.get("cast_shadows", True)))
    units_enum = getattr(unreal, "LightUnits", None)
    if units_enum is not None and spec.get("units") == "LUMENS" and hasattr(comp, "set_intensity_units"):
        lumens = getattr(units_enum, "LUMENS", None)
        if lumens is not None: comp.set_intensity_units(lumens)


def _apply_light_spec(unreal, actor, spec):
    kind = str(spec.get("type", "POINT")).upper()
    loc, rot = spec.get("location", [0.0, 0.0, 300.0]), spec.get("rotation", [0.0, 0.0, 0.0])
    if hasattr(actor, "set_actor_location_and_rotation"):
        actor.set_actor_location_and_rotation(
            unreal.Vector(float(loc[0]), float(loc[1]), float(loc[2])),
            unreal.Rotator(float(rot[0]), float(rot[1]), float(rot[2])), False, False,
        )
    comp = getattr(actor, "light_component", None) or (
        actor.get_component_by_class(getattr(unreal, "LightComponent", object)) if hasattr(actor, "get_component_by_class") else None
    )
    _set_light_common(unreal, comp, spec)
    if comp is None: return
    if kind == "SUN":
        if hasattr(comp, "set_atmosphere_sun_light"):
            try: comp.set_atmosphere_sun_light(True)
            except Exception: pass
        if hasattr(comp, "set_editor_property"):
            try: comp.set_editor_property("light_source_angle", float(spec.get("source_angle", 0.53)))
            except Exception: pass
    elif kind == "POINT":
        if hasattr(comp, "set_source_radius"): comp.set_source_radius(float(spec.get("source_radius", 10.0)))
    elif kind == "SPOT":
        if hasattr(comp, "set_outer_cone_angle"): comp.set_outer_cone_angle(float(spec.get("outer_cone_angle", 45.0)))
        if hasattr(comp, "set_inner_cone_angle"): comp.set_inner_cone_angle(float(spec.get("inner_cone_angle", 30.0)))
        if hasattr(comp, "set_source_radius"): comp.set_source_radius(float(spec.get("source_radius", 10.0)))
    elif kind == "AREA":
        if hasattr(comp, "set_source_width"): comp.set_source_width(float(spec.get("source_width", 100.0)))
        if hasattr(comp, "set_source_height"): comp.set_source_height(float(spec.get("source_height", 100.0)))


def _light_class_for(unreal, kind):
    return getattr(unreal, {"SUN": "DirectionalLight", "POINT": "PointLight", "SPOT": "SpotLight", "AREA": "RectLight"}.get(kind, "PointLight"), None)


def _sync_lights(unreal, lights):
    existing = {}
    for actor in _all_actors(unreal):
        if not _has_tag(actor, TAG_LIGHT): continue
        for tag in getattr(actor, "tags", ()):
            text = str(tag)
            if text.startswith(TAG_LIGHT_PREFIX): existing[text[len(TAG_LIGHT_PREFIX):]] = actor; break
    wanted = {}
    for spec in lights or ():
        name = str(spec.get("name", ""))
        if not name: continue
        wanted[name] = spec
        actor, cls = existing.get(name), _light_class_for(unreal, str(spec.get("type", "POINT")).upper())
        if actor is not None and cls is not None and not isinstance(actor, cls):
            _destroy_actor(unreal, actor); actor = None
        if actor is None and cls is not None:
            actor = _spawn_actor(unreal, cls, spec.get("location", [0, 0, 300]), spec.get("rotation", [0, 0, 0]))
            if actor is not None: _add_tags(actor, TAG_ROOT, TAG_LIGHT, TAG_LIGHT_PREFIX + name)
        if actor is not None: _apply_light_spec(unreal, actor, spec)
    for old_name, old_actor in existing.items():
        if old_name not in wanted: _destroy_actor(unreal, old_actor)


def _spawn_sky_dome(unreal):
    asset_lib = getattr(unreal, "EditorAssetLibrary", None)
    if asset_lib is None or not hasattr(asset_lib, "load_asset"): return None
    try: mesh = asset_lib.load_asset("/Engine/EngineSky/SM_SkySphere.SM_SkySphere")
    except Exception: mesh = None
    if mesh is None: return None
    dome = _spawn_from_object(unreal, mesh, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    if dome is None: return None
    if hasattr(dome, "set_actor_scale3d"): dome.set_actor_scale3d(unreal.Vector(400.0, 400.0, 400.0))
    sm_comp = getattr(dome, "static_mesh_component", None)
    if sm_comp is not None:
        if hasattr(sm_comp, "set_cast_shadow"):
            try: sm_comp.set_cast_shadow(False)
            except Exception: pass
        if hasattr(sm_comp, "set_material"):
            try:
                mat = asset_lib.load_asset("/Engine/EngineSky/M_SimpleSkyDome.M_SimpleSkyDome")
                if mat is not None: sm_comp.set_material(0, mat)
            except Exception: pass
    _add_tags(dome, TAG_ROOT, TAG_WORLD, "AngeloSkyDome")
    return dome


def _level_has_project_look(unreal):
    """Return True if the loaded UE project level already has non-Angelo lighting, sky, fog, or post-process."""
    classes = tuple(c for c in (getattr(unreal, n, None) for n in _PROJECT_LOOK_CLASSES) if isinstance(c, type))
    for actor in _all_actors(unreal):
        if _has_tag(actor, TAG_ROOT):
            continue
        if (classes and isinstance(actor, classes)) or type(actor).__name__ in _PROJECT_LOOK_CLASSES:
            return True
    return False


def _sync_world(unreal, world_spec, *, use_project_look=False):
    if use_project_look and _level_has_project_look(unreal):
        _clear_tagged(unreal, TAG_WORLD)
        return
    if not isinstance(world_spec, dict) and not use_project_look:
        return
    world_spec = world_spec if isinstance(world_spec, dict) else {}
    sky_actor, atmo_actor, dome_actor = None, None, None
    sky_cls, atmo_cls = getattr(unreal, "SkyLight", None), getattr(unreal, "SkyAtmosphere", None)
    for actor in _all_actors(unreal):
        if not _has_tag(actor, TAG_WORLD): continue
        if _has_tag(actor, "AngeloSkyDome"): dome_actor = actor
        elif atmo_cls is not None and isinstance(actor, atmo_cls): atmo_actor = actor
        elif sky_actor is None: sky_actor = actor
    if use_project_look:
        # Empty project level: apply clean neutral studio skylight without forcing generic sky dome / fog.
        for extra in (atmo_actor, dome_actor):
            if extra is not None: _destroy_actor(unreal, extra)
    else:
        if atmo_actor is None and atmo_cls is not None:
            atmo_actor = _spawn_actor(unreal, atmo_cls, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
            if atmo_actor is not None: _add_tags(atmo_actor, TAG_ROOT, TAG_WORLD)
        if dome_actor is None:
            _spawn_sky_dome(unreal)
    if sky_actor is None and sky_cls is not None:
        sky_actor = _spawn_actor(unreal, sky_cls, (0.0, 0.0, 500.0), (0.0, 0.0, 0.0))
        if sky_actor is not None: _add_tags(sky_actor, TAG_ROOT, TAG_WORLD)
    if sky_actor is not None:
        comp = getattr(sky_actor, "light_component", None)
        if comp is not None:
            _set_movable(unreal, comp)
            if hasattr(comp, "set_editor_property"):
                try: comp.set_editor_property("real_time_capture", True)
                except Exception: pass
            strength = max(0.35 if use_project_look else 0.0, float(world_spec.get("strength", 1.0)) * 0.45)
            color = [0.88, 0.88, 0.9] if use_project_look else world_spec.get("color", [0.5, 0.5, 0.5])
            if hasattr(comp, "set_intensity"): comp.set_intensity(strength)
            linear_cls = getattr(unreal, "LinearColor", None)
            if linear_cls is not None and hasattr(comp, "set_light_color"):
                comp.set_light_color(linear_cls(float(color[0]), float(color[1]), float(color[2]), 1.0))
            if hasattr(comp, "recapture_sky"): comp.recapture_sky()


def _mesh_components(unreal, actor):
    comps = []
    for attr in ("static_mesh_component", "skeletal_mesh_component"):
        c = getattr(actor, attr, None)
        if c is not None and c not in comps: comps.append(c)
    if not comps and hasattr(actor, "get_components_by_class"):
        mc = getattr(unreal, "MeshComponent", None) or getattr(unreal, "PrimitiveComponent", None)
        if mc is not None:
            try: comps.extend(list(actor.get_components_by_class(mc) or ()))
            except Exception: pass
    return comps


def _match_override_asset(mat_name, slot_name, actor_label, loaded_map):
    probes = [s.lower() for s in (mat_name, slot_name, actor_label) if s]
    for probe in probes:
        if probe in loaded_map and probe != "default":
            return loaded_map[probe]
    for key, asset in loaded_map.items():
        if key != "default" and any(key in probe for probe in probes):
            return asset
    return loaded_map.get("default")


def _extract_gltf_material_params(unreal, orig_mat):
    if orig_mat is None: return {}, {}
    tex_found, vec_found, mel = {}, {}, getattr(unreal, "MaterialEditingLibrary", None)
    def _read_param(name, mat_attr, mel_attr):
        for target, attr in ((orig_mat, mat_attr), (mel, mel_attr)):
            fn = getattr(target, attr, None) if target is not None else None
            if callable(fn):
                try:
                    val = fn(name) if target is orig_mat else fn(orig_mat, name)
                    if val is not None: return val
                except Exception: pass
        return None
    for role, names in (("base", _TEX_BASE), ("normal", _TEX_NORMAL), ("mask", _TEX_MASK)):
        for n in names:
            v = _read_param(n, "get_texture_parameter_value", "get_material_instance_texture_parameter_value")
            if v is not None: tex_found[role] = v; break
    for n in _VEC_TINT:
        v = _read_param(n, "get_vector_parameter_value", "get_material_instance_vector_parameter_value")
        if v is not None: vec_found["tint"] = v; break
    return tex_found, vec_found


def _apply_material_overrides(unreal, mesh_actors, mat_map):
    """Resolve fork UE MaterialInterface overrides, transfer glTF textures onto MIDs, and assign to mesh sections."""
    asset_lib = getattr(unreal, "EditorAssetLibrary", None)
    if not isinstance(mat_map, dict) or not mat_map or asset_lib is None or not hasattr(asset_lib, "load_asset"):
        return 0
    loaded = {}
    for k, path in mat_map.items():
        try: asset = asset_lib.load_asset(str(path))
        except Exception: asset = None
        if asset is not None: loaded[str(k).strip().lower()] = asset
    if not loaded: return 0
    overridden, mat_lib = 0, getattr(unreal, "MaterialLibrary", None)
    tex_targets = (("base", ("BaseColorTexture", "DiffuseTexture", "MainTex")),
                   ("normal", ("NormalMap", "NormalTexture")), ("mask", ("MaskTexture", "ORMTexture")))
    for actor in mesh_actors:
        label = actor.get_actor_label() if hasattr(actor, "get_actor_label") else (actor.get_name() if hasattr(actor, "get_name") else "")
        for comp in _mesh_components(unreal, actor):
            n_slots = int(comp.get_num_materials()) if hasattr(comp, "get_num_materials") else (len(list(comp.get_materials() or ())) if hasattr(comp, "get_materials") else 0)
            slot_names = list(comp.get_material_slot_names() or ()) if hasattr(comp, "get_material_slot_names") else []
            for idx in range(n_slots):
                orig = comp.get_material(idx) if hasattr(comp, "get_material") else None
                mname = orig.get_name() if (orig is not None and hasattr(orig, "get_name")) else ""
                parent = _match_override_asset(mname, str(slot_names[idx]) if idx < len(slot_names) else "", str(label), loaded)
                if parent is None: continue
                mid = None
                if hasattr(comp, "create_dynamic_material_instance"):
                    try: mid = comp.create_dynamic_material_instance(idx, parent)
                    except Exception: mid = None
                if mid is None and mat_lib is not None and hasattr(mat_lib, "create_dynamic_material_instance"):
                    try: mid = mat_lib.create_dynamic_material_instance(None, parent)
                    except Exception: mid = None
                if mid is not None:
                    texs, vecs = _extract_gltf_material_params(unreal, orig)
                    if hasattr(mid, "set_texture_parameter_value"):
                        for role, pnames in tex_targets:
                            if role in texs:
                                for p in pnames:
                                    try: mid.set_texture_parameter_value(p, texs[role])
                                    except Exception: pass
                    if "tint" in vecs and hasattr(mid, "set_vector_parameter_value"):
                        for p in ("Tint", "BaseColor"):
                            try: mid.set_vector_parameter_value(p, vecs["tint"])
                            except Exception: pass
                if hasattr(comp, "set_material"):
                    comp.set_material(idx, mid if mid is not None else parent); overridden += 1
    return overridden


def _sync_actor_transforms(unreal, transforms):
    if not isinstance(transforms, dict) or not transforms: return
    for actor in _all_actors(unreal):
        if not _has_tag(actor, TAG_MESH): continue
        obj_name = ""
        for tag in getattr(actor, "tags", ()):
            text = str(tag)
            if text.startswith(TAG_OBJ_PREFIX): obj_name = text[len(TAG_OBJ_PREFIX):]; break
        if obj_name and obj_name in transforms:
            xform = transforms[obj_name]
            loc, rot, scl = xform.get("location", [0.0, 0.0, 0.0]), xform.get("rotation", [0.0, 0.0, 0.0]), xform.get("scale", [1.0, 1.0, 1.0])
            if hasattr(actor, "set_actor_location_and_rotation"):
                actor.set_actor_location_and_rotation(
                    unreal.Vector(float(loc[0]), float(loc[1]), float(loc[2])),
                    unreal.Rotator(float(rot[0]), float(rot[1]), float(rot[2])), False, False,
                )
            if hasattr(actor, "set_actor_scale3d"):
                actor.set_actor_scale3d(unreal.Vector(float(scl[0]), float(scl[1]), float(scl[2])))


def sync_scene(unreal, glb_path, state):
    """Replace Angelo-owned mesh actors from ``glb_path`` and synchronize materials, lights, and world."""
    _clear_tagged(unreal, TAG_MESH)
    spawned, mesh_actors = 0, []
    if glb_path and os.path.isfile(glb_path):
        scene_actors = _import_glb_scene(unreal, glb_path)
        if scene_actors:
            for actor in scene_actors:
                label = actor.get_actor_label() if hasattr(actor, "get_actor_label") else (actor.get_name() if hasattr(actor, "get_name") else f"Mesh_{spawned}")
                _add_tags(actor, TAG_ROOT, TAG_MESH, TAG_OBJ_PREFIX + str(label))
                mesh_actors.append(actor); spawned += 1
        else:
            for asset in _import_glb_assets(unreal, glb_path):
                if _is_mesh_asset(unreal, asset):
                    actor = _spawn_from_object(unreal, asset)
                    if actor is not None:
                        name = asset.get_name() if hasattr(asset, "get_name") else f"Mesh_{spawned}"
                        _add_tags(actor, TAG_ROOT, TAG_MESH, TAG_OBJ_PREFIX + str(name))
                        mesh_actors.append(actor); spawned += 1
            _sync_actor_transforms(unreal, state.get("transforms", {}))
        _finish_asset_compilation(unreal)
    mat_map = state.get("material_override_map")
    overridden = _apply_material_overrides(unreal, mesh_actors, mat_map) if mat_map else 0
    _sync_lights(unreal, state.get("lights", ()))
    _sync_world(unreal, state.get("world"), use_project_look=bool(state.get("use_project_look", False)))
    out = {"spawned_meshes": spawned, "lights": len(state.get("lights", ()))}
    if mat_map:
        out["materials_overridden"] = overridden
    return out


def sync_delta(unreal, state):
    """Apply transform, light, and world updates without re-importing scene geometry."""
    _sync_actor_transforms(unreal, state.get("transforms", {}))
    _sync_lights(unreal, state.get("lights", ()))
    _sync_world(unreal, state.get("world"), use_project_look=bool(state.get("use_project_look", False)))
    return {"lights": len(state.get("lights", ()))}


def run_command(unreal, cmd):
    """Dispatch one command dictionary from ``bridge_cmd.json``."""
    action = str(cmd.get("action", "")).strip()
    state = {}
    state_path = cmd.get("state_path", "")
    if state_path and os.path.isfile(state_path):
        with open(state_path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
    if "use_project_look" in cmd and "use_project_look" not in state:
        state["use_project_look"] = bool(cmd["use_project_look"])
    if "material_override_map" in cmd and "material_override_map" not in state:
        state["material_override_map"] = cmd["material_override_map"]
    if action == "sync_scene": return sync_scene(unreal, cmd.get("glb_path", ""), state)
    if action == "sync_delta": return sync_delta(unreal, state)
    if action == "clear": return {"removed": _clear_tagged(unreal, TAG_ROOT)}
    raise ValueError(f"Unknown AngeloRender bridge action: {action}")


def _write_result(path, payload):
    if not path: return
    try:
        tmp = str(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle: json.dump(payload, handle, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError: pass


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or not os.path.isfile(args[0]): return 1
    with open(args[0], "r", encoding="utf-8") as handle: cmd = json.load(handle)
    result_path = cmd.get("result_path", "")
    try:
        import unreal  # type: ignore  # Provided by Unreal Engine's PythonScriptPlugin.
        payload = {"ok": True, **run_command(unreal, cmd)}
        _write_result(result_path, payload)
        if hasattr(unreal, "log"): unreal.log("AngeloRender: " + json.dumps(payload, separators=(",", ":")))
        return 0
    except Exception as exc:
        _write_result(result_path, {"ok": False, "error": f"{type(exc).__name__}: {exc}"}); raise


if __name__ == "__main__":
    raise SystemExit(main())
