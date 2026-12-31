# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The bound scene's allow-listed settings: handle, exact revision, read and stage copy.

Scene settings (render, sampling, colour management, frame range, active
camera, units) are scene-level state with no object revision. A program binds
them through the scene's document handle (``scn:<epoch>:<uid>``, the same form
as object handles) and ``settings_revision``: a digest of exactly the settings
``property_set`` can write (the common paths it reports, the proven Cycles
settings and every other path ``rna_rules`` admits under the scene's roots),
the World, view-layer visibility and markers, so a manual change to any of
them between observation and commit fails the program closed, while unrelated
scene edits do not. Main thread only; reads RNA, never evaluates or changes
the scene.
"""

import hashlib
import json
import math

from .action_properties import PROPERTY_PATHS, SCENE, plain, setting_value, settings_holder
from .rna_rules import PROVEN_RUNTIME, PropertyPathError, resolve
from .scene_read_values import label
from .refusal_codes import coded
from .rna_fields import declaration_memo, property_declarations

SCENE_PATHS = tuple(path for path, spec in PROPERTY_PATHS.items() if spec[0] == SCENE)
# 3: view-layer collection visibility joined the digest; 4: timeline markers; 5: every admitted Cycles setting;
# 6: other admitted scene settings. 7: saved Scene storage, including implicit effects.
REVISION_VERSION = 7
# The World's complete exact RNA (and its node tree) joins the revision, bounded.
MAX_WORLD_ITEMS = 100000
MAX_LISTED_IMAGES = 64


def scene_handle(scene):
    from . import scene_queries
    return scene_queries.object_handle(scene)


def _available(scene, path):
    try:
        return resolve(scene, path, allocate=False)
    except (AttributeError, PropertyPathError):
        return None


def _revision_value(value):
    if hasattr(value, "session_uid"):
        return int(value.session_uid)
    return _finite(plain(value))


def raw_values(scene):
    """{path: value} of every allow-listed scene setting this build has; camera as session UID."""
    values = {}
    for path in SCENE_PATHS:
        found = _available(scene, path)
        if found is None:
            continue
        values[path] = _revision_value(setting_value(*found))
    return values


def proven_values(scene):
    """{path: value} of the admitted Python-defined settings the report leaves out, for the revision only.

    A setting a program may write is one a stale plan must be refused for:
    ``rna_rules.PROVEN_RUNTIME`` plus v3.3.0 ``Scene.cycles_curves.*`` beyond ``raw_values``.
    """
    from .rna_rules import ADMITTED_RUNTIME_BY_OWNER
    values = {}
    for path in sorted(PROVEN_RUNTIME | ADMITTED_RUNTIME_BY_OWNER.get("Scene", frozenset())):
        found = None if path in PROPERTY_PATHS else _available(scene, path)
        if found is not None:
            values[path] = _revision_value(setting_value(*found))
    return values


# (declaration_generation, groups) of every scene settings struct beyond the common paths:
# keyed by declaration_generation() so add-on registration/unregistration invalidates it.
_GENERIC_GROUPS = None
# Admitted scene roots another part of the binding covers (_generic_groups).
UNREVISIONED_ROOTS = frozenset({"world", "frame_current"})


def clear_caches():
    """Clear cached generic scene settings groups (called on add-on unregister)."""
    global _GENERIC_GROUPS
    _GENERIC_GROUPS = None


def _generic_groups():
    global _GENERIC_GROUPS
    from . import exact_fence
    gen = exact_fence.declaration_generation()
    if _GENERIC_GROUPS is None or gen is None or _GENERIC_GROUPS[0] != gen:
        import bpy
        from .rna_rules import SCENE_ROOTS, writable_groups
        # The World is covered whole by world_state; the common paths by raw_values; the current frame by every
        # program's bound frame (program_context), so a timeline move stays a recoverable frame-only change.
        groups = tuple(writable_groups(bpy.types.Scene.bl_rna, SCENE_ROOTS - UNREVISIONED_ROOTS,
                                       frozenset(SCENE_PATHS)))
        if gen is not None:
            _GENERIC_GROUPS = (gen, groups)
        return groups
    return _GENERIC_GROUPS[1]


def generic_values(scene):
    """{path: value} of every other scene setting ``property_set`` may write, for the revision only.

    ``rna_rules`` admits any writable setting under ``SCENE_ROOTS``
    (``render.border_min_x``, ``eevee.gi_diffuse_bounces``, ``sync_mode``), so
    the revision must cover them all or a stale binding would overwrite a
    manual change. One read per setting along a
    precomputed plan (about 280 settings); an object pointer is its session
    UID. A settings struct the scene does not have reads as None; one whose
    instance type differs from the plan is digested whole. An unset owned
    runtime group contributes its declared defaults without allocation.
    """
    values = {}
    for segments, struct, leaves in _generic_groups():
        key = ".".join(segments)
        prefix = key + "." if segments else ""
        try:
            holder, rna = settings_holder(scene, prefix + leaves[0])
        except (AttributeError, PropertyPathError):
            values[key] = None
            continue
        if holder is not None and rna.identifier != struct:
            values[key] = {"struct": rna.identifier, "rna": _whole(holder)}
            continue
        declarations = property_declarations(rna)
        for name in leaves:
            values[prefix + name] = _revision_value(setting_value(holder, declarations[name]))
    return values


def _whole(holder):
    """Complete bounded RNA of a settings struct whose type the plan does not know."""
    from .program_dependencies import _rna_values
    from .program_jobs import ProgramError
    from .scene_read_values import SceneQueryError
    try:
        return _rna_values(holder, budget=[MAX_WORLD_ITEMS, MAX_WORLD_ITEMS * 8])
    except ProgramError as error:
        raise coded(SceneQueryError("Scene settings revision unavailable: a settings struct exceeds its bounded read"),
                    "UNSUPPORTED") from error


def _finite(value):
    if isinstance(value, list):
        return [_finite(item) for item in value]
    return repr(value) if type(value) is float and not math.isfinite(value) else value


def world_state(world):
    """Exact bounded state of a World and its node tree (identity plus complete RNA)."""
    if world is None:
        return None
    from .program_dependencies import _rna_values
    from .program_jobs import ProgramError
    from .scene_read_values import SceneQueryError
    budget = [MAX_WORLD_ITEMS, MAX_WORLD_ITEMS * 8]
    try:
        return {"uid": int(world.session_uid), "rna": _rna_values(world, budget=budget),
                "tree": _rna_values(world.node_tree, budget=budget) if world.node_tree is not None else None}
    except ProgramError as error:
        raise coded(SceneQueryError("Scene settings revision unavailable: the World exceeds its bounded read"),
                    "UNSUPPORTED") from error


def settings_revision(scene, *, _raw=None):
    """Exact digest of the allow-listed settings and the World (64 hex characters, like object revisions)."""
    from .action_visibility import layer_rows
    from .anim_markers import revision_rows
    from .native_fingerprint import settings_storage
    with declaration_memo():
        values = raw_values(scene) if _raw is None else _raw
        world, layers, markers = world_state(scene.world), layer_rows(scene), revision_rows(scene)
        proven, generic = proven_values(scene), generic_values(scene)
    stored = settings_storage(scene, [MAX_WORLD_ITEMS * 8], include_frame=False, required=False)
    payload = json.dumps([REVISION_VERSION, int(scene.session_uid), values, world, layers, markers, proven, generic, stored],
                         sort_keys=True, allow_nan=False, separators=(",", ":"))
    revision = hashlib.blake2b(payload.encode(), digest_size=32).hexdigest()
    from .recovery_evidence import scene_capture
    scene_capture(scene, revision, values, world, layers, markers, proven=proven, generic=generic)
    return revision


def images():
    """Loaded image datablocks an environment can use: IDs, names and sizes, never paths."""
    import bpy
    from .action_world import image_id
    listed = []
    for image in bpy.data.images:
        if len(listed) >= MAX_LISTED_IMAGES:
            break
        if image.source in {"FILE", "GENERATED", "TILED"} and image.type in {"IMAGE", "UV_TEST", "MULTILAYER"}:
            # No size: reading it loads an unloaded image file from disk.
            listed.append({"id": image_id(image), "name": label(image.name), "source": image.source,
                           "loaded": bool(image.has_data)})
    return listed


def observe(window):
    """Read-only ``angelo_scene_settings`` result for the bound scene."""
    from . import scene_queries
    scene = window.scene
    with declaration_memo():
        raw = raw_values(scene)
        revision = settings_revision(scene, _raw=raw)
    values = dict(raw)
    if values.get("camera") is not None:
        values["camera"] = scene_queries.object_handle(scene.camera)
    from .action_world import summary
    from .action_world_spec import WorldGraphError, world_graph
    world = scene.world
    image = None
    if world is not None:
        try:
            environment = world_graph(world)["environment"]
            image = environment.image if environment is not None else None
        except WorldGraphError:
            pass
    # "handle"/"revision" are the binding keys short identifiers shorten and resolve.
    return {"handle": scene_handle(scene), "name": label(scene.name), "revision": revision,
            "values": values, "unavailable_in_build": [path for path in SCENE_PATHS if path not in values],
            "world": summary(world, image), "world_users": world.users if world is not None else 0,
            "world_graph": world_graph_names(world), "world_shows": _world_shows(scene),
            "images": images(), **_markers(scene), **_available_engines(scene), **_exact_ipc_physics(), **_jolt_rigid_body(), **_anyhair_volumetric(), **_installed_engines(), **_v250(scene),
            "note": ("Bind scene edits with this handle and revision in an angelo_scene_program write_set; "
                     "property_set and world_configure take the scene handle as target. An environment or a TEX_IMAGE node uses an image "
                     "ID listed here. Values are the bound scene's current settings, not a render.")}


def _world_shows(scene):
    """What the World shows, where its sun is beside the Sun lights, and how bright it shows (world_surface)."""
    from . import world_surface
    try:
        return world_surface.shows(scene.world, getattr(scene.render, "engine", None), scene)
    except (ReferenceError, RuntimeError, AttributeError, TypeError, ValueError, KeyError):
        return None  # Optional evidence: the settings read stands without it.


def _available_engines(scene):
    """Built-in engines including Angelo's shipped Unreal 5.9 RenderEngine bridge (``ANGELO_UNREAL``)."""
    from . import system_readiness
    try:
        ur = system_readiness.unreal_render_readiness(scene=scene)
    except (AttributeError, RuntimeError, TypeError, OSError):
        ur = {"engine_id": "ANGELO_UNREAL", "ready": False, "source": "unknown", "default_rhi": "AUTO"}
    return {
        "available_engines": [
            {"id": "BLENDER_EEVEE", "name": "EEVEE", "shipped": True, "ready": True},
            {"id": "CYCLES", "name": "Cycles", "shipped": True, "ready": True},
            {"id": "BLENDER_WORKBENCH", "name": "Workbench", "shipped": True, "ready": True},
            {
                "id": "ANGELO_UNREAL",
                "name": "Unreal 5.9",
                "shipped": True,
                "ready": bool(ur.get("ready")),
                "source": ur.get("source", "missing"),
                "default_rhi": ur.get("default_rhi", "AUTO"),
                "note": (
                    "Angelo's built-in Unreal 5.9 RenderEngine (Lumen/Path Tracer via out-of-process local UE 5.9 "
                    "AgentEditor/UnrealEditor; zero Epic binaries bundled)."
                ),
            },
        ]
    }


def _exact_ipc_physics():
    """Live Exact IPC cloth/soft-body/inflatable & Cosserat hair availability (``system_readiness``)."""
    from . import system_readiness
    try:
        info = system_readiness._exact_ipc_physics_info()
    except Exception:  # noqa: BLE001
        info = {
            "available": False, "hair_available": False,
            "recommended_device": "unavailable", "recommended_hair_device": "unavailable",
            "has_gpu": False, "has_metal": False, "has_cuda": False, "gpu_name": "", "preparing": False,
        }
    try:
        air = system_readiness._coupled_airflow_native_info()
    except Exception:  # noqa: BLE001
        air = {"available": False, "recommended_backend": "UNAVAILABLE", "has_metal": False, "has_cuda": False, "has_hip": False, "has_oneapi": False}
    air_avail = bool(air.get("available"))
    air_backends = list(air.get("backends") or ())
    if not air_backends and air_avail:
        air_backends = ["CPU"] + [b for b, k in (("METAL", "has_metal"), ("CUDA", "has_cuda"), ("HIP", "has_hip"), ("ONEAPI", "has_oneapi")) if air.get(k)]
    return {
        "exact_ipc_physics": {
            "available": bool(info.get("available")),
            "hair_available": bool(info.get("hair_available")),
            "recommended_device": str(info.get("recommended_device") or "unavailable"),
            "recommended_hair_device": str(info.get("recommended_hair_device") or "unavailable"),
            "has_gpu": bool(info.get("has_gpu")),
            "has_metal": bool(info.get("has_metal")),
            "has_cuda": bool(info.get("has_cuda")),
            "gpu_name": str(info.get("gpu_name") or ""),
            "preparing": bool(info.get("preparing")),
        },
        "coupled_airflow_native": {
            "available": air_avail,
            "recommended_backend": str(air.get("recommended_backend") or ("CPU" if air_avail else "UNAVAILABLE")),
            "backends": air_backends,
            "has_metal": bool(air.get("has_metal")),
            "has_cuda": bool(air.get("has_cuda")),
            "has_hip": bool(air.get("has_hip")),
            "has_oneapi": bool(air.get("has_oneapi")),
        },
    }


def _jolt_rigid_body():
    """Live Jolt 5.6.0 rigid-body & bonded destruction availability (``system_readiness``)."""
    from . import system_readiness
    try:
        info = system_readiness._jolt_rigid_body_info()
    except Exception:  # noqa: BLE001
        info = {"available": False, "version": "", "double_precision": False, "deterministic": False, "cpu_threads": 0}
    return {
        "jolt_rigid_body": {
            "available": bool(info.get("available")),
            "abi_version": int(info.get("abi_version") or 0),
            "version": str(info.get("version") or ""),
            "double_precision": bool(info.get("double_precision")),
            "deterministic": bool(info.get("deterministic")),
            "cpu_threads": int(info.get("cpu_threads") or 0),
        }
    }


def _anyhair_volumetric():
    """Live native C++20 volumetric hair, beard & Cards v2 availability (``system_readiness``)."""
    from . import system_readiness
    try:
        info = system_readiness._anyhair_volumetric_info()
    except Exception:  # noqa: BLE001
        info = {"available": False, "groom_abi": 0, "cards_v2_abi": 0, "cpu_threads": 0}
    return {
        "anyhair_volumetric": {
            "available": bool(info.get("available")),
            "groom_abi": int(info.get("groom_abi") or 0),
            "cards_v2_abi": int(info.get("cards_v2_abi") or 0),
            "cpu_threads": int(info.get("cpu_threads") or 0),
            "deterministic_cpu_bvh4": bool(info.get("deterministic_cpu_bvh4", False)),
        }
    }


def _installed_engines():
    """Render engines an add-on installed (render.engine accepts them; Auto asks before setting one), only when
    there are any, so a stock install reads nothing more (render_extensions.addon_engines)."""
    from . import render_extensions
    try:
        found = render_extensions.addon_engines()
    except (AttributeError, RuntimeError, TypeError):
        return {}
    return {"installed_engines": [{"id": identifier, "name": label(name)} for identifier, name in sorted(found.items())],
            "installed_engines_note": ("render.engine also takes these add-on engines' ids. They render with their "
                                       "own settings and materials; Auto asks the person before setting one, and "
                                       "renders and looks with one need approval")} if found else {}


def _markers(scene):
    """Timeline markers for the read (marker_edit addresses them by name), only when there are any."""
    from .anim_markers import summary
    return {"markers": summary(scene)} if len(scene.timeline_markers) else {}


def _v250(scene):
    """Compact read-only v2.5.0 scene inspection (Takes & Light Mixer), only when present."""
    from .scene_read_fields import v250_scene_summary
    info = v250_scene_summary(scene)
    return {"v250": info} if info else {}


def world_graph_names(world, limit=48):
    """The World graph's node names and types and its links, which node_edit addresses (bounded)."""
    tree = getattr(world, "node_tree", None)
    if tree is None:
        return None
    return {"nodes": [[label(node.name), node.bl_idname] for node in list(tree.nodes)[:limit]],
            "links": [[label(link.from_node.name), link.from_socket.identifier, label(link.to_node.name),
                       link.to_socket.identifier] for link in list(tree.links)[:limit]],
            "truncated": len(tree.nodes) > limit or len(tree.links) > limit}


def execute(window, args):
    """Closed main-thread ``angelo_scene_settings`` dispatch: no cache or object scan."""
    from . import scene_queries
    from .scene_spec import validate_scene
    validate_scene("angelo_scene_settings", args)
    scene_queries._main_thread()
    return dict(observe(window), document_epoch=scene_queries._epoch, read_only=True)
