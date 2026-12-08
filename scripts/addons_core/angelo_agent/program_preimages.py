# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bind saved settings storage and seal the final staged result across Accept."""

from .action_properties import data_family
from .program_jobs import ProgramError
from .program_transfers import SETTINGS_WRITES, settings_owner, settings_steps
from .ui_text import n_

WORLD_SHARING = "world_sharing"
BEFORE = "settings_before"
AFTER = "settings_after"
SCENE_LINKS = ("camera", "render.bake.cage_object")


def written_settings(program):
    return [(target, path) for operation in program.get("operations", ())
            for target, path, _value in settings_steps(operation)]


def require_settings_undo(writes, data, scope):
    if not writes:
        return
    reason = settings_mode_refusal(data)
    if reason is not None:
        raise ProgramError(str(reason), code="UNSUPPORTED")
    if scope is None or not scope.settings_undo:
        from .program_undo import settings_undo_refusal
        raise ProgramError(str(settings_undo_refusal()), code="UNSUPPORTED")


# Pose Mode has no Undo type of its own: memfile Undo restores it. Every other mode keeps its own
# Undo step or session state (Edit, Sculpt, the paint modes, particle edit, Grease Pencil edit).
SETTINGS_UNDO_MODES = frozenset({"OBJECT", "POSE"})


def settings_mode_refusal(data):
    """The first owner in Main whose mode the Before snapshot cannot restore, if any."""
    from .display_text import Text
    from .scene_read_values import label

    for obj in data.objects:
        if obj.mode not in SETTINGS_UNDO_MODES:
            return Text(n_('"{object}" is in a mode with its own Undo; switch it to Object or Pose Mode'),
                        object=label(obj.name))
    return None


def _keyed_owners(program):
    return tuple(dict.fromkeys((reference, family) for reference, path in written_settings(program)
                               for family in (None, data_family(path))))


def _roots(backend, binding, stage=None, *, live=False):
    scene_binding = binding.get("scene")
    original = stage is None or live
    roots = dict(binding["originals"] if original else stage.objects)
    if stage is not None:
        roots.update(stage.context.aliases)
    if scene_binding is not None:
        roots[scene_binding["handle"]] = backend.scene if original else stage.scene
    return roots


def _scene_links(scene):
    return (scene.camera, scene.render.bake.cage_object)


def _uid(block):
    return int(block.session_uid) if block is not None else 0


def _identity(binding, stage, *, live, scene=None):
    """Normalise session IDs across staging, file hydration and adopted ID copies.

    Every object the program created has one stage-local identity: an aliased one its alias's, any other its
    persistent number (``stage_new_objects.identity``), given when the stage is sealed and carried through a
    file-backed load, so the seal and the settings log name it the same way before and after a retained preview.
    ``scene``: the live Scene a commit adopted the new objects into (``live``)."""
    from . import stage_links, stage_new_objects
    from .program_object_clones import MATERIAL_SOURCE

    ids = {}
    initial_data = binding[BEFORE]["data"]
    shape_keys = binding[BEFORE]["shape_keys"]
    for reference, staged in stage.objects.items():
        original = binding["originals"][reference]
        root = original if live else staged
        if root.data is not None:
            ids[_uid(root.data)] = initial_data.get(reference) or _uid(root.data)
            keys = getattr(root.data, "shape_keys", None)
            if keys is not None and shape_keys.get(reference):
                ids[_uid(keys)] = shape_keys[reference]
        ids[_uid(root)] = _uid(original)
    for index, (_reference, obj) in enumerate(sorted(stage.context.aliases.items())):
        token = (1 << 63) + 4 * index
        for offset, block in enumerate((obj, obj.data, obj.active_material)):
            if block is not None:
                ids.setdefault(_uid(block), token + offset)
    for copy, original in stage_links.originals(stage).items():
        ids.setdefault(copy, _uid(original))
    if not live:
        for obj in stage_new_objects.new_objects(stage):
            stage_new_objects.identity(stage.extras, obj)
    numbers = stage_new_objects.numbered(stage.extras)
    # Only a commit that created objects walks the scenes for them; a plain setting reads no live object here.
    holders = (list(getattr(stage.scene, "objects", ())) + list(getattr(scene, "objects", ()) if live else ())
               if numbers else ())
    for obj in holders:
        number = numbers.get(_uid(obj))
        if number is not None:
            for offset, block in enumerate((obj, obj.data, obj.active_material)):
                if block is not None:
                    ids.setdefault(_uid(block), (1 << 62) + 4 * number + offset)
    action_sources = stage.extras.get("action_sources", {})
    action_source_uids = stage.extras.setdefault("_action_source_uids", {})
    for block in (*stage.owned_ids, *stage.context.created_ids):
        # Every private clone names its source (materials, node trees, particle settings...), whatever its type:
        # a clone's session number changes when a retained preview is loaded, its source's never does.
        source = block.get(MATERIAL_SOURCE)
        if source:
            ids[_uid(block)] = int(source)
        if block.id_type == "ACTION":
            uid = _uid(block)
            if block.name in action_sources:
                action_source_uids[str(uid)] = action_sources[block.name]
                ids[uid] = action_sources[block.name]
            elif str(uid) in action_source_uids:
                ids[uid] = action_source_uids[str(uid)]
    new_actions = {_uid(block) for block in (*stage.owned_ids, *stage.context.created_ids)
                   if block.id_type == "ACTION" and _uid(block) not in ids}
    if new_actions:
        for index, (reference, staged) in enumerate(sorted(stage.objects.items())):
            root = binding["originals"][reference] if live else staged
            data = root.data
            for offset, holder in enumerate((root, data, getattr(data, "shape_keys", None),
                                             getattr(root, "active_material", None))):
                anim = getattr(holder, "animation_data", None)
                action = getattr(anim, "action", None) if anim is not None else None
                if action is not None and _uid(action) in new_actions:
                    ids.setdefault(_uid(action), (1 << 61) + 4 * index + offset)
    return ids


def stage_private_keys():
    """Every ID property staging writes on the IDs it owns and never commits: the stage scene's own markers (its
    stage name, the evaluation hold, reference anchors) and each copy's provenance. The seal reads every owner
    without them (a live owner never has them). ``test_native_settings_projection.py`` fails when a
    ``_angelo_stage*`` marker is defined outside this set."""
    from . import stage_guard, stage_new_objects
    from .legacy_names import PROGRAM_STAGE
    from .program_material_provenance import CLONE_MARKER, COPY_MARKER, MARKER
    from .program_object_clones import MATERIAL_SOURCE
    from .stage_links import REF_ANCHORS, REFERENCE, REFERENCE_STAND_IN, STAND_IN
    return (*PROGRAM_STAGE, stage_guard.HOLD, REF_ANCHORS, MATERIAL_SOURCE, MARKER, CLONE_MARKER,
            COPY_MARKER, REFERENCE, REFERENCE_STAND_IN, STAND_IN, stage_new_objects.MARKER)


def _storage(backend, binding, stage=None, *, live=False):
    from . import native_fingerprint
    from .program_dependencies import fingerprint_budget

    roots = _roots(backend, binding, stage, live=live)
    ids = _identity(binding, stage, live=live, scene=backend.scene) if stage is not None else {}
    staged = stage is not None and not live
    private_keys = stage_private_keys()
    budget = [fingerprint_budget()[1]]
    result = {}
    for target, family in _keyed_owners(binding["program"]):
        root = roots.get(target)
        block = settings_owner(root, family)
        if block is None or block.id_type == "IMAGE":
            continue  # The kernel gives the path refusal, or a preceding kernel creates the owner.
        # The same projection on every side: staging's markers never reach a live owner, and reading without
        # them also drops an empty ID-property group, which a live owner can hold and a staged one does not.
        result[(target, family)] = native_fingerprint.settings_storage(block, budget, ids, private_keys)
        if family is None and block.id_type == "SCENE":
            links = tuple(ids.get(_uid(obj), _uid(obj)) for obj in _scene_links(block))
            if staged:
                # A Scene's undeclared links are absent on the isolated copy by construction.
                # Carry their bound identity, unless a logged write has now addressed the link.
                before = binding[BEFORE]["scene_links"]
                copied = {_uid(obj) for obj in binding["originals"].values()}
                paths = {path for reference, path, _ in stage.extras.get(SETTINGS_WRITES, ()) if reference == target}
                links = tuple(old if old and old not in copied and path not in paths and not new else new
                              for path, old, new in zip(SCENE_LINKS, before, links))
            result[(target, "scene_links")] = links
    return result


def capture_binding(backend, binding):
    """Capture the original owners before copies, setters, or stage evaluation."""
    program = binding["program"]
    writes = written_settings(program)
    if not writes:
        return
    from .action_schemas import WRAPPED_KINDS

    for operation in program["operations"]:
        kind = operation["kind"]
        if settings_steps(operation):
            continue  # Every kernel's declared settings writes are logged and replayed (record_settings).
        if (kind in WRAPPED_KINDS or kind == "operator_run"
                or kind == "world_configure" and any(data_family(path) == "world" for _, path in writes)):
            raise ProgramError("Settings writes need their own program when another kernel writes settings",
                               code="UNSUPPORTED")
    _check_scene_coverage(backend, binding, writes)
    binding[BEFORE] = {
        "storage": _storage(backend, binding),
        "scene_links": tuple(_uid(obj) for obj in _scene_links(backend.scene)) if binding.get("scene") else (),
        "data": {reference: _uid(obj.data) for reference, obj in binding["originals"].items()},
        "shape_keys": {reference: _uid(getattr(obj.data, "shape_keys", None))
                       for reference, obj in binding["originals"].items()},
        "objects": {reference: _uid(obj) for reference, obj in binding["originals"].items()},
    }


def check_binding(backend, binding):
    before = binding.get(BEFORE)
    if before is not None:
        _check_scene_coverage(backend, binding, written_settings(binding["program"]))
        if _storage(backend, binding) != before["storage"]:
            raise ProgramError("Stored settings changed after binding; observe the scene again", code="STALE_SETTING")


# Scene settings whose RNA setter and update write only the Scene's own link and runtime state (window sync, depsgraph
# tags): the binding compares the link by identity (SCENE_LINKS). No other stored data can change through them, so
# sequencer and compositor data beside them is out of their reach. tests/test_native_scene_setter_reach.py reads each
# one's setter and update in rna_scene.cc and fails when either reaches further.
PROJECTION_LOCAL_SCENE_PATHS = frozenset(SCENE_LINKS)


def _check_scene_coverage(backend, binding, writes):
    scene = binding.get("scene")
    paths = [path for reference, path in writes if scene is not None and reference == scene["handle"]]
    if not paths:
        return
    # Other Scene settings can update original sequencer/compositor storage (a frame range invalidates the strips
    # that use the scene). These graphs are absent from the stage's Scene settings copy, so replay cannot prove those
    # stored effects: gate each write by whether its setter reaches past the projection.
    editor = getattr(backend.scene, "sequence_editor", None)
    if (any(path not in PROJECTION_LOCAL_SCENE_PATHS for path in paths)
            and ((editor is not None and editor.strips) or getattr(backend.scene, "compositor_effects", None))):
        raise ProgramError("The scene has sequencer or compositor data outside settings verification", code="UNSUPPORTED")
    for path in paths:
        if data_family(path) != "world":
            _require_projected(backend.scene, path)
    if any(path == "render.engine" for _, path in writes):
        from .program_dependencies import _bpy

        if any(other.compositor_effects for other in _bpy().data.scenes):
            raise ProgramError("Render engine changes reach compositor data outside the staged scene", code="UNSUPPORTED")


# The RNA structs of the Scene storage the native seal digests (write_scene_settings in
# bpy_angelo_settings_storage.hh; tests/test_native_settings_projection.py pins the two lists together).
# Add-on settings groups live in the Scene's ID properties, which the seal digests too.
PROJECTED_SCENE_STRUCTS = frozenset({
    "RenderSettings", "ColorManagedViewSettings", "ColorManagedDisplaySettings",
    "ColorManagedInputColorspaceSettings", "DisplaySafeAreas", "UnitSettings", "SceneEEVEE", "SceneGpencil",
    "SceneHydra"})
# The Scene's own links: the binding compares them (SCENE_LINKS), the World by its family.
SCENE_LINK_ROOTS = frozenset({"camera", "world"})


def _property_group(struct):
    while struct is not None:
        if struct.identifier == "PropertyGroup":
            return True
        struct = getattr(struct, "base", None)
    return False


def _require_projected(scene, path):
    """Refuse a Scene path whose stored holder the seal cannot see (Workbench display, rigid body world)."""
    from .rna_fields import property_declarations

    root = path.split(".", 1)[0].split("[", 1)[0]
    prop = property_declarations(scene.bl_rna).get(root)
    if prop is None or prop.type not in {"POINTER", "COLLECTION"} or root in SCENE_LINK_ROOTS:
        return  # A Scene scalar: stored in the projected render, physics, audio, unit and flag storage.
    struct = prop.fixed_type
    if struct.identifier in PROJECTED_SCENE_STRUCTS or _property_group(struct):
        return
    from .display_text import Text
    raise ProgramError(str(Text(n_("This scene setting ({setting}) is outside settings verification"), setting=root)),
                       code="UNSUPPORTED")


def seal(backend, stage):
    if BEFORE in stage.binding:
        stage.extras[AFTER] = _storage(backend, stage.binding, stage)


def verify_stage(backend, stage):
    expected = getattr(stage, "extras", {}).get(AFTER)  # A stage without settings has no seal.
    if expected is not None and _storage(backend, stage.binding, stage) != expected:
        raise ProgramError("The retained stage's stored settings changed after verification", code="CHECK_FAILED")


def verify_live(backend, stage):
    if BEFORE not in stage.binding:
        return
    if stage.extras.get(AFTER) != _storage(backend, stage.binding, stage, live=True):
        raise ProgramError("Live stored settings differ from the verified stage", code="CHECK_FAILED")


def verify_restore(binding):
    """Read the restored owners by session UID. Every old RNA wrapper is now stale."""
    from types import SimpleNamespace
    from .program_storage import _main_ids

    before = binding[BEFORE]
    ids = _main_ids()
    restored = dict(binding, originals={reference: ids[uid] for reference, uid in before["objects"].items()})
    scene = ids[binding["scene_uid"]]
    if _storage(SimpleNamespace(scene=scene), restored) != before["storage"]:
        raise ProgramError("Stored settings differ from the pre-commit state after Undo", code="RECOVERY_REQUIRED")


def check_world(backend, stage):
    """Verify World identity and sharing before replay."""
    sharing = stage.extras.get(WORLD_SHARING)
    if sharing is not None:
        world = backend.scene.world
        if _uid(world) != sharing["uid"]:
            raise ProgramError("The bound World changed before replay", code="STALE_SETTING")
        if not sharing["isolated"] and _world_users(backend, stage, world)[0]:
            raise ProgramError("The bound World gained other users before replay", code="STALE_SETTING")


def _world_users(backend, stage, world):
    """(count, names) of the World's users beside the bound scene and the stage (a fake user counts)."""
    from .node_edit_commit import other_users
    owned = {int(block.session_uid) for block in list(stage.owned_ids) + list(getattr(stage.context, "created_ids", ()) or ())}
    return other_users(world, [backend.scene], owned)


def stage_scene_paths(backend, stage):
    """Isolate the World when a scene settings path will write it."""
    scene = stage.binding.get("scene")
    if scene is None:
        return
    program = stage.binding["program"]
    paths = (path for target, path in written_settings(program) if target == scene["handle"])
    if any(data_family(path) == "world" for path in paths):
        _private_world(backend, stage)


def _private_world(backend, stage):
    world = backend.scene.world
    if world is None:
        return
    if world.library is not None or getattr(world, "override_library", None) is not None:
        raise ProgramError("A linked World cannot be edited natively", code='UNSUPPORTED')
    others, _who = _world_users(backend, stage, world)
    from .stage_names import hide

    private = hide(stage.extras, backend._track(stage, world.copy()), world.name)
    if private.node_tree is not None:
        backend._track(stage, private.node_tree)
    # Route the complete graph through the ordinary stage linker. Its stand-ins
    # keep outside IDs out of the bundle while preserving their correspondence.
    stage.extras[WORLD_SHARING] = {"uid": int(world.session_uid), "isolated": bool(others)}
    stage.scene.world = private


def isolated_world(stage):
    """Whether settings replay must copy the bound scene's shared World first."""
    return bool((stage.extras.get(WORLD_SHARING) or {}).get("isolated"))
