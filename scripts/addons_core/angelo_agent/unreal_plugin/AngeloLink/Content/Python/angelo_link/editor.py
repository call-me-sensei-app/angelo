# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Angelo Link's Unreal side: the durable layer, and the live layer when the Angelo Link Live plugin is enabled.

* "Edit in Angelo" in the Content Browser's asset context menu and the level's actor context menu: the asset (or the
  selected actor's mesh asset) is checked (``assets.refusal``) and Angelo is asked to open it; Angelo asks the person.
* When Angelo says ``saved`` (it wrote the asset's source file), the asset is re-imported with its own import
  settings and its package saved, so the person's save in Angelo is durable here too.
* The live layer (``scene`` frames) is the Angelo Link Live plugin's native module (``live``): with it, this client
  says ``live`` in its handshake and each live scene shows in place of the asset's instances in the open level,
  unsaved, until Angelo's save is re-imported (or the link ends). Without it the client says ``durable`` only and
  Angelo sends no live scenes.

Everything runs on the editor's game thread from a Slate post-tick callback; the socket never blocks. While Angelo is
in front, Unreal throttles a background editor to 3 ticks a second (UEditorEngine::GetMaxTickRate), so a request or
a re-import can wait up to a third of a second to start.
"""

import os
import subprocess
import sys

import unreal

from . import VERSION, assets, link_client, live

OWNER = "AngeloLink"
_state = {"client": None, "tick": None, "entries": [], "linked": "", "waiting": "", "next_id": 1, "saving": {},
          "scene": 0, "saved_scene": 0,   # The newest live scene's version, and the newest one a save covers.
          "save": None}   # The "save" of Angelo's newest "saved", echoed in the re-import's acknowledgement.
SAVE_TRIES = 20   # Ticks a re-imported asset's package may stay dirty (its mesh still building) before giving up.


def _project_root():
    return unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()).rstrip("/\\")


def _project_name():
    return unreal.SystemLibrary.get_game_name()


def _notify(text, warning=False):
    (unreal.log_warning if warning else unreal.log)("Angelo Link: " + text)


def start():
    if _state["client"] is not None:
        return
    _state["client"] = link_client.LinkClient(
        {"unreal": unreal.SystemLibrary.get_engine_version(), "project": _project_root(),
         "project_name": _project_name(), "plugin": VERSION,
         "capabilities": capabilities()}, _on_message)
    _state["tick"] = unreal.register_slate_post_tick_callback(_tick)
    _register_menus()


def capabilities():
    """What this editor tells Angelo it does: re-import, live preview, acks, MaterialX Interchange & Live Link v2."""
    if live.available():
        caps = ["durable", "live", "acks", "bidirectional", "shaders", "material_v2", "materialx", "blobs", "play_sync"]
        if live.supports_cage_stream():
            caps.append("cage_stream")
        return caps
    return ["durable", "acks", "bidirectional", "materialx"]


def push_actor_transform_delta(actor):
    """Push an Unreal actor's world transform live back to Angelo (Z-up LH cm -> Angelo)."""
    client = _state["client"]
    if actor is None or client is None or not client.is_ready():
        return False
    loc = actor.get_actor_location()
    rot = actor.get_actor_rotation().quaternion()
    scl = actor.get_actor_scale3d()
    client.request({
        "type": "transform_sync",
        "name": actor.get_actor_label(),
        "location": [float(loc.x), float(loc.y), float(loc.z)],
        "rotation_quat": [float(rot.x), float(rot.y), float(rot.z), float(rot.w)],
        "scale": [float(scl.x), float(scl.y), float(scl.z)],
    })
    return True


def push_material_delta(material_name, parameters, color_space="linear"):
    """Push MaterialX / PBR scalar or color parameter edits live back to Angelo."""
    client = _state["client"]
    if not material_name or not parameters or client is None or not client.is_ready():
        return False
    client.request({"type": "material_params", "material": str(material_name), "parameters": dict(parameters),
                    "color_space": str(color_space), "origin": "manual"})
    return True


def stop():
    client = _state["client"]
    if client is None:
        return
    if _state["linked"] and client.is_ready():
        client.request({"type": "close", "id": _new_id(), "project": _project_root(), "asset": _state["linked"]})
        client.poll()
    client.close()
    live.shutdown()
    unreal.unregister_slate_post_tick_callback(_state["tick"])
    menus = unreal.ToolMenus.get()
    menus.unregister_owner_by_name(OWNER)
    menus.refresh_all_widgets()
    _state.update(client=None, tick=None, entries=[], linked="", waiting="", saving={}, scene=0, saved_scene=0)


def _tick(delta):
    client = _state["client"]
    if client is not None:
        client.poll()
        if _state["linked"] and not client.is_ready():   # The link broke (Angelo quit): nothing live any more.
            _end_live(_state["linked"])
            _state["linked"] = ""
            _notify("The link to Angelo ended: %s" % client.last_error, True)
    for package in list(_state["saving"]):
        _save_when_built(package)
    from . import bidirectional
    bidirectional.poll_outbound_edits(delta, _state.get("linked", ""), client, push_actor_transform_delta)


def _save_when_built(package):
    """Save the re-imported ``package`` once Interchange has finished with it: the re-import returns before the mesh
    is rebuilt, and the build marks the package dirty again (a save right away leaves it unsaved). Each package waits
    on its own (``_state["saving"]``, with the save it answers): Angelo can send one asset's "saved", its "ended" and
    the next asset's "saved" in one poll, and the second re-import must never drop the first one's save."""
    saving = _state["saving"][package]
    subsystem = unreal.get_editor_subsystem(unreal.EditorAssetSubsystem)
    asset = subsystem.load_asset(package)
    manager = unreal.InterchangeManager.get_interchange_manager_scripted()
    if not asset or saving["tries"] >= SAVE_TRIES:
        del _state["saving"][package]
        _notify("Couldn't save %s after its update." % package.rsplit("/", 1)[-1], True)
        _report(package, "reimport_failed", **_save_echo(saving["save"]))
        return
    if manager.is_interchange_active() or manager.is_object_being_imported(asset):
        return
    saving["tries"] += 1
    if subsystem.save_loaded_asset(asset, True) and not _dirty(package):
        del _state["saving"][package]
        if package == _state["linked"] and _state["scene"] <= _state["saved_scene"]:
            live.clear()   # The asset now holds what the preview showed; a newer live scene keeps its preview.
        _notify("Updated %s from Angelo." % asset.get_name())
        _report(package, "reimported", **_save_echo(saving["save"]))


def _dirty(package):
    return package in [item.get_name() for item in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()]


def _save_echo(save=None):
    """Which of Angelo's saves a re-import answers (default: the newest "saved"; {} for an Angelo that doesn't
    number them)."""
    save = _state["save"] if save is None else save
    return {"save": save} if type(save) is int and save >= 0 else {}


def _report(asset, code, **extra):
    client = _state["client"]
    if client is not None and client.is_ready():
        client.request(dict({"type": "status", "asset": asset, "code": code}, **extra))


def _end_live(asset):
    live.clear()
    live.set_live(False)
    _state.update(scene=0, saved_scene=0)


def _show_scene(asset, version, payload):
    """Angelo's live .glb of the linked asset: show it in place of the asset's instances, and tell Angelo."""
    try:
        shown, error = live.show(asset, payload)
    except Exception as failure:   # A bad frame never stops the link; the earlier preview stays.
        shown, error = -1, "%s: %s" % (type(failure).__name__, failure)
    if shown < 0:
        _notify("Couldn't show Angelo's live edit: %s" % error, True)
        _report(asset, "preview_failed", version=version)
        return
    _state["scene"] = version
    _report(asset, "previewed", version=version, instances=shown)


def _new_id():
    _state["next_id"] += 1
    return str(_state["next_id"])


# Asking Angelo ------------------------------------------------------------------------------------------------------

def describe(asset):
    try:
        data = asset.get_editor_property("asset_import_data")
    except Exception:
        data = None
    sources = list(data.extract_filenames()) if data is not None else []
    package = asset.get_outermost().get_name()
    return {"path": asset.get_path_name(), "package": package, "name": asset.get_name(),
            "class": asset.get_class().get_name(), "sources": sources,
            "assets_from_source": _assets_from(sources[0], package) if len(sources) == 1 and sources[0] else 1}


def _assets_from(source, package):
    """How many mesh assets in the project were imported from ``source``: one source imported as several assets
    (Interchange's default makes each glTF mesh its own static mesh) can't be written back into one of them. Found
    through the asset registry's import tag (only the candidates that name the file's basename are loaded) and, as a
    backstop, the asset's own folder, where Interchange puts every asset of one import. A stored Interchange node
    container can't tell: it holds only its own asset's factory node (InterchangeImportCommon.cpp,
    EndSetupAssetData)."""
    library = unreal.EditorAssetLibrary
    base = os.path.basename(source).lower()
    paths = set(library.list_assets(package.rsplit("/", 1)[0], recursive=False, include_folder=False))
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    for cls in ("StaticMesh", "SkeletalMesh"):
        try:
            found = registry.get_assets_by_class(unreal.TopLevelAssetPath("/Script/Engine", cls))
        except Exception:
            found = []
        for data in found:
            if base in str(data.get_tag_value("AssetImportData") or "").lower():
                paths.add(str(data.package_name))
    matched = set()   # Loaded objects' paths: the folder lists object paths, the registry package names.
    for path in sorted(paths):
        other = library.load_asset(path)
        if not isinstance(other, (unreal.StaticMesh, unreal.SkeletalMesh)) or other.get_path_name() in matched:
            continue
        data = other.get_editor_property("asset_import_data")
        names = [name for name in (data.extract_filenames() if data is not None else []) if name]
        try:
            if names and os.path.samefile(names[0], source):
                matched.add(other.get_path_name())
        except OSError:
            continue
    return max(len(matched), 1)


def edit_asset(asset, actor=""):
    """Ask Angelo to open ``asset`` (a loaded StaticMesh or SkeletalMesh)."""
    description = describe(asset)
    refused = assets.refusal(description, _project_root())
    if refused is not None:
        _notify(refused[1], True)
        return False
    client = _state["client"]
    if not client.ensure_connected():
        _notify(client.last_error, True)
        return False
    _state["waiting"], _state["waiting_id"] = description["package"], _new_id()   # Only its own answer ends the wait.
    client.request(assets.open_request(_state["waiting_id"], description, _project_root(), _project_name(), actor))
    return True


def edit_selected_actor():
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_selected_level_actors()
    if len(actors) != 1:
        _notify("Select one actor to edit in Angelo.", True)
        return False
    actor = actors[0]
    meshes = [component.static_mesh for component in actor.get_components_by_class(unreal.StaticMeshComponent)
              if component.static_mesh]
    meshes += [component.get_skeletal_mesh_asset()
               for component in actor.get_components_by_class(unreal.SkeletalMeshComponent)
               if component.get_skeletal_mesh_asset()]
    unique = {mesh.get_path_name(): mesh for mesh in meshes}
    if len(unique) != 1:
        _notify("%s shows %d mesh assets; open the one to edit from the Content Browser."
                % (actor.get_actor_label(), len(unique)), True)
        return False
    return edit_asset(next(iter(unique.values())), actor.get_actor_label())


# Angelo's messages --------------------------------------------------------------------------------------------------

def _on_message(header, payload):
    kind, asset = header.get("type"), str(header.get("asset", ""))
    if kind == "pending":
        _notify("Angelo is asking whether to open %s." % asset.rsplit("/", 1)[-1])
        _bring_angelo_forward()
    elif kind == "opened":
        _state.update(linked=asset, scene=0, saved_scene=0)
        answer = str(header.get("id", ""))   # None: the agent's request, by asset; never an earlier one's late answer.
        if (answer == _state.get("waiting_id")) if answer else (_state["waiting"] == asset):
            _state["waiting"] = ""
        live.set_live(live.available())
        _notify("%s is open in Angelo. %s" % (asset.rsplit("/", 1)[-1], "Your changes show here live; saving there "
                "updates the asset." if live.available() else "Saving there updates it here."))
    elif kind == "scene" and asset == _state["linked"]:
        _show_scene(asset, int(header.get("version") or 0), payload)
    elif kind == "cage_topo" and asset == _state["linked"]:
        _apply_cage_topo(asset, header, payload)
    elif kind == "cage_delta" and asset == _state["linked"]:
        _apply_cage_delta(asset, header, payload)
    elif kind == "refused":
        if str(header.get("id", "")) == _state.get("waiting_id"):
            _state["waiting"] = ""
        if header.get("code") != "superseded":
            _notify(str(header.get("message", "Angelo didn't open the asset.")), True)
    elif kind == "saved" and asset == _state["linked"]:
        # The live scene the save holds (Angelo stamps it); an Angelo that doesn't say: the newest one shown.
        _state["saved_scene"] = int(header.get("scene_version", _state["scene"]) or 0)
        _state["save"] = header.get("save")
        if not reimport(asset):
            _report(asset, "reimport_failed", **_save_echo())
    elif kind == "ended" and asset == _state["linked"]:
        _end_live(asset)
        _state["linked"] = ""
        _notify("Angelo stopped editing %s." % asset.rsplit("/", 1)[-1])
    elif kind == "scene_delta":
        _apply_scene_delta(header)
    elif kind in ("material_state", "material_params"):
        _apply_material_message(header)
    elif kind == "status":
        _notify(str(header.get("message", "")), str(header.get("code", "")).endswith("failed"))


def _apply_material_message(header):
    from . import bidirectional
    patched = bidirectional.apply_material_params([header], _state.get("linked", ""))
    if header.get("type") == "material_state" and _state["client"] and _state["client"].is_ready():
        _state["client"].request({
            "type": "material_status", "uid": str(header.get("uid", "")),
            "material": str(header.get("material", "")),
            "topology_hash": str(header.get("topology_hash", "")),
            "status": "applied", "patched": patched,
        })


def _apply_cage_topo(asset, header, payload):
    """Register an AGCT v1 base-cage topology handshake before streaming AGCD deltas."""
    crc = int(header.get("topo_crc", 0) or 0)
    obj_name = str(header.get("object") or header.get("mesh") or "")
    try:
        ok, error = live.set_cage_topology(payload, object_name=obj_name)
    except Exception as failure:
        ok, error = False, "%s: %s" % (type(failure).__name__, failure)
    if not ok:
        _notify("Couldn't register Angelo cage topology: %s" % error, True)
        _report(asset, "cage_topo_failed", topo_crc=crc)
        return
    _report(asset, "cage_topo_ready", topo_crc=crc)


def _apply_cage_delta(asset, header, payload):
    """Apply an AGCD v1 live deformed cage frame onto existing preview meshes with optional Unreal subdivision."""
    subdiv = max(0, min(3, int(header.get("subdiv_level", 1) or 0)))
    frame = int(header.get("frame", 0) or 0)
    try:
        updated, error = live.update_cage(payload, subdiv_level=subdiv)
    except Exception as failure:
        updated, error = -1, "%s: %s" % (type(failure).__name__, failure)
    if updated < 0:
        _notify("Couldn't apply Angelo cage frame: %s" % error, True)
        _report(asset, "cage_failed", frame=frame)
        return
    _report(asset, "cage_updated", frame=frame, instances=updated)


def _apply_scene_delta(header):
    """Apply live bidirectional transform & material deltas strictly to linked asset actors."""
    from . import bidirectional
    bidirectional.apply_scene_delta(header, _state.get("linked", ""))


def reimport(package, save=True):
    """Re-import ``package`` from its source file with its own import settings, then (``save``) save its package once
    it is built. True when the re-import ran."""
    subsystem = unreal.get_editor_subsystem(unreal.EditorAssetSubsystem)
    asset = subsystem.load_asset(package)
    if not asset:
        _notify("%s no longer exists." % package, True)
        return False
    data = asset.get_editor_property("asset_import_data")
    if isinstance(data, getattr(unreal, "InterchangeAssetImportData", ())):
        if not _pin_pipelines(data):
            _notify("Didn't update %s: its import settings can't keep every mesh of the file Angelo wrote."
                    % asset.get_name(), True)
            return False
        parameters = unreal.ImportAssetParameters()
        parameters.set_editor_property("is_automated", True)
        done = unreal.InterchangeManager.get_interchange_manager_scripted().reimport_asset(asset, parameters)
        done = bool(done[0] if isinstance(done, tuple) else done)
    else:
        source = list(data.extract_filenames())[0] if data is not None else ""
        task = unreal.AssetImportTask()
        for key, value in (("filename", source), ("destination_path", package.rsplit("/", 1)[0]),
                           ("destination_name", asset.get_name()), ("replace_existing", True),
                           ("replace_existing_settings", False), ("automated", True), ("save", False)):
            task.set_editor_property(key, value)
        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
        done = bool(task.get_editor_property("imported_object_paths"))
    if not done:
        _notify("Couldn't re-import %s." % asset.get_name(), True)
    else:
        sources = list(data.extract_filenames()) if data is not None and hasattr(data, "extract_filenames") else []
        if sources and sources[0]:
            try:
                from . import materialx_import, omi_physics
                materialx_import.import_sidecars(package, sources[0])
                omi_physics.apply_omi_collision(asset, sources[0])
            except Exception:
                pass
        if save:
            _state["saving"][package] = {"tries": 0, "save": _state["save"]}   # Saved from the tick once built.
    return done


# What a re-import keeps of the source Angelo wrote, set on the asset's own stored common mesh settings: the file's
# normals (Blender's custom and split normals; Interchange recomputes them by default, which smooths away weighted and
# bevel shading and shows seams where the exporter split vertices at UV seams: InterchangeGenericCommonMeshesProperties
# bRecomputeNormals, UE 5.8.2), with MikkTSpace tangents computed from them (Blender's glTF writes none).
KEEP_NORMALS = (("recompute_normals", False), ("recompute_tangents", True), ("use_mikk_t_space", True))


def _pin_pipelines(data):
    """Make the asset's own stored Interchange pipelines combine every static mesh of its source into it and keep the
    file's normals (``KEEP_NORMALS``). Angelo writes the source as one scene; a re-import that doesn't combine maps the
    asset to one of the file's meshes and drops the rest (UE 5.8.2: after Angelo added a second object, the asset held
    only the new cube). True when a mesh pipeline took the combine setting; the values set are logged; the other
    import settings are the asset's own."""
    found, pinned = False, {}
    pipelines = list(data.get_pipelines())   # A cache of the stored ones: written back below, for the re-import.
    for pipeline in pipelines:
        for owner in (pipeline, _property(pipeline, "mesh_pipeline")):
            if owner is not None and _property(owner, "combine_static_meshes_behavior") is not None:
                owner.set_editor_property("combine_static_meshes_behavior",
                                          unreal.InterchangeCombineStaticMeshesBehavior.ALL)
                found = True
        common = _property(pipeline, "common_meshes_properties")
        for name, value in KEEP_NORMALS if common is not None else ():
            if _property(common, name) is not None:
                common.set_editor_property(name, value)
                pinned[name] = _property(common, name)
    if found:
        data.set_pipelines(pipelines)
        unreal.log("Angelo Link: re-import pipeline settings %s" % dict(pinned, combine_static_meshes_behavior="ALL"))
    return found


def _property(owner, name):
    try:
        return owner.get_editor_property(name)
    except Exception:
        return None


def _bring_angelo_forward():
    app = _state["client"].app_path
    if sys.platform == "darwin" and app.endswith(".app") and os.path.isdir(app):
        subprocess.Popen(["open", "-a", app])


# Menus --------------------------------------------------------------------------------------------------------------

@unreal.uclass()
class AngeloEditAsset(unreal.ToolMenuEntryScript):
    """Content Browser > asset context menu > Edit in Angelo."""

    @unreal.ufunction(override=True)
    def execute(self, context):
        found = context.find_by_class(unreal.ContentBrowserAssetContextMenuContext)
        selected = list(found.get_editor_property("selected_assets")) if found else []
        if len(selected) != 1:
            _notify("Select one asset to edit in Angelo.", True)
            return
        asset = unreal.get_editor_subsystem(unreal.EditorAssetSubsystem).load_asset(str(selected[0].package_name))
        if asset:
            edit_asset(asset)


@unreal.uclass()
class AngeloEditActor(unreal.ToolMenuEntryScript):
    """Level viewport / Outliner > actor context menu > Edit in Angelo."""

    @unreal.ufunction(override=True)
    def execute(self, context):
        edit_selected_actor()


def _register_menus():
    menus = unreal.ToolMenus.get()
    for menu_name, cls in (("ContentBrowser.AssetContextMenu", AngeloEditAsset),
                           ("LevelEditor.ActorContextMenu", AngeloEditActor)):
        menu = menus.extend_menu(menu_name)
        entry = cls()
        entry.init_entry(OWNER, menu_name, "AngeloLink", "AngeloLink.EditInAngelo", "Edit in Angelo",
                         "Edit this mesh in Angelo; saving there re-imports it here")
        menu.add_menu_entry_object(entry)
        _state["entries"].append(entry)   # Keep the entry objects alive.
    menus.refresh_all_widgets()
