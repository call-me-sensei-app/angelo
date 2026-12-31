# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Export for a game engine and prove the file: the engine's preset, the preflight, the write, and a read-back that
compares the file with the scene. Main thread.

``export(window, path, request)`` writes one file at ``path`` (a new file the caller owns) and returns a plain-data
report in English, with object, bone and action names and never a local path:

* ``preset``: the exporter options used, the engine profile's (``engine_preflight.profile``: Unity's own Blender
  conversion, Godot's import settings, Blender's defaults) with the engine conventions of ``PRESETS`` over it;
* ``preflight``: the engine rules on the scene as that preset writes it (``engine_preflight.run``);
* ``readback``: the file imported again by the importer that reads it as the engine's does (``READBACK``), compared
  with the scene by ``engine_reimport`` (hierarchy, bounds, bones, skin influences, materials, colour spaces, local
  paths) and ``engine_reimport_detail`` (rotation and scale, bone rest frames, normals, UV maps, shape keys, clips
  and the pose across each clip);
* ``verified``: whether the comparison ran, independently of finding severity and publication.
* ``verdict``: ``clean`` (verified with no warnings or errors), ``warnings``, ``errors`` or ``unverified``.

The scene is never changed: the read-back's import is removed and the selection, frame and modes are restored
(``engine_reimport.read_back``). doc/angelo/engine_export.rst is the contract.
"""

import os
import time
from collections import defaultdict
from dataclasses import dataclass, field

from . import engine_preflight, engine_reimport, engine_reimport_detail as detail, owned_paths
from . import engine_export_takes as animation
from . import engine_reimport_channels
from .engine_export_errors import ExportFailure, diagnostic
from .engine_export_state import UnsupportedMode, preserve, preserve_gltf_export

# Engine conventions over each profile, from the engines' import contracts (engine_rules.SOURCES and the
# measurements in doc/angelo/engine_export.rst). FBX only: the glTF profiles are the engines' own already.
# * Leaf bones ("<bone>_end") become real joints in Unity's and Unreal's skeletons (rule leaf_bones) and in
#   Godot's (its FBX import, ufbx, keeps every node).
# * Image paths: file names only (rule absolute_paths): the engines relink textures by name, and no folder of this
#   computer is in the file.
# * Clips: a take per action, timed from its own start, with every object that has a slot of it (one clip of a
#   whole scene stays one clip, baked once), and no take per NLA strip (with both on, Blender's exporter writes each
#   clip twice; with strips on and actions off it writes none when there is no strip).
_FBX = {"add_leaf_bones": False, "path_mode": "STRIP", "bake_anim_use_all_actions": True,
        "bake_anim_use_action_slots": True, "bake_anim_use_nla_strips": False}
# * Unity: as every engine, a take per action. Unity's own .blend conversion writes one take over the scene's frame
#   range, which cuts a clip longer than the range and starts it a frame late.
PRESETS = {
    ("UNITY", "FBX"): dict(_FBX),
    ("UNREAL", "FBX"): dict(_FBX, mesh_smooth_type="FACE"),
    ("GODOT", "FBX"): dict(_FBX),
    # Roblox Studio imports embedded PBR textures from FBX; STRIP would drop every image texture.
    ("ROBLOX", "FBX"): dict(_FBX, path_mode="COPY", embed_textures=True, apply_unit_scale=True),
    # VRChat Unity Avatar FBX: FBX All, -Z Forward, Y Up, no leaf bones, Y/X primary/secondary bone axes.
    ("VRCHAT", "FBX"): dict(_FBX, apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL",
                            axis_forward="-Z", axis_up="Y", primary_bone_axis="Y", secondary_bone_axis="X"),
}
# Which Blender importer reads the file back as the engine's does: Unity and Unreal read FBX with Autodesk's SDK,
# which Blender's Python importer follows; Godot reads FBX with ufbx, Blender's native importer.
READBACK = {"GODOT": "NATIVE"}
SEVERITY_RANK = {"info": 0, "warn": 1, "error": 2}


def preset(target, fmt, params=None):
    """The exporter options an engine export uses for ``target`` and ``fmt``."""
    options = engine_preflight.profile(target, fmt, params)
    options.update(PRESETS.get((target, fmt), {}))
    return options


def _write(window, path, fmt, options, selection_only):
    """Write to Angelo's staged path and return the byte size and any writer-reported skipped tracks."""
    import bpy
    owned_paths.require_writable(path)
    from .engine_export_state import suppress_camera_flatten
    skipped_tracks = []
    with suppress_camera_flatten():
        if fmt == "FBX":
            with preserve(window):
                import addon_utils
                if not hasattr(bpy.types, "EXPORT_SCENE_OT_fbx"):
                    addon_utils.enable("io_scene_fbx", default_set=False, persistent=False)
                settings = dict(options)
                if "object_types" in settings:
                    settings["object_types"] = set(settings["object_types"])
                result = bpy.ops.export_scene.fbx(filepath=path, check_existing=False, use_selection=selection_only,
                                                  **settings)
        else:
            with preserve_gltf_export(window, animated=options.get("export_animations", True)) as (export_id, skipped_tracks):
                result = bpy.ops.export_scene.gltf(filepath=path, check_existing=False, export_format="GLB",
                                                   use_active_scene=True, use_selection=selection_only,
                                                   will_save_settings=False, gltf_export_id=export_id, **options)
    if "FINISHED" not in result or not os.path.isfile(path) or not (size := os.path.getsize(path)):
        raise RuntimeError("Blender's exporter didn't write the file")
    return size, skipped_tracks


def _worst(findings):
    rank = max((SEVERITY_RANK.get(finding["severity"], 0) for finding in findings), default=0)
    return {0: "clean", 1: "warnings", 2: "errors"}[rank]


@dataclass
class SourceEvidence:
    snapshot: dict
    detail: dict
    poses: dict
    spans: dict
    slots: dict
    offsets: dict
    aliases: dict = field(default_factory=dict)
    findings: list = field(default_factory=list)


def _source(context, objects, fmt, options):
    scene, graph = context.scene, context.evaluated_depsgraph_get()
    source = engine_reimport.snapshot(objects, scene, graph)
    described = detail.describe(objects, scene, graph)
    inventory = animation.source_takes(objects, fmt, options)
    bake_step = options.get("bake_anim_step", 1.0) if fmt == "FBX" else None
    offsets = {name: detail.sample_offsets(span, bake_step) for name, span in inventory.spans.items()}
    poses = detail.sample_poses(inventory, scene, offsets)
    return SourceEvidence(source, described, poses, inventory.spans,
                          animation.slot_evidence(objects, inventory, offsets), offsets,
                          aliases=inventory.aliases, findings=inventory.findings)


def _not_verified(importer, started, error):
    skipped = isinstance(error, UnsupportedMode)
    if not skipped:
        diagnostic("read-back", error)
    finding = (engine_reimport._finding("reimport_skipped", "warn", "", "Read-back was skipped in this mode",
                                        "Object or Edit Mode", "unsupported mode") if skipped else
               engine_reimport._finding("reimport_failed", "warn", "", "The file couldn't be verified",
                                        "a complete read-back comparison", "comparison failed"))
    return {"verified": "skipped" if skipped else False, "findings": [finding], "importer": importer, "clips": [],
            "ms": round((time.perf_counter() - started) * 1000.0, 1)}


def _importer(fmt, target):
    return READBACK.get(target, "PYTHON") if fmt == "FBX" else "GLTF"


def readback(window, path, fmt, target, objects, scene, *, source=None, _animation_protected=False):
    """Compare the read-back with the supplied source evidence, or capture it before importing."""
    import bpy
    started = time.perf_counter()
    importer = _importer(fmt, target)
    try:
        with preserve(window, object_mode=True, modes={"OBJECT", "EDIT"}, animation=not _animation_protected) as context:
            if source is None:
                source = _source(context, objects, fmt, preset(target, fmt))
            document = None
            if fmt == "GLB":
                from .gltf_checks import read_document
                document = read_document(path)
            takes = animation.file_takes(path, fmt, document)
            aliases = animation.match_fbx_aliases(takes, source.aliases) if fmt == "FBX" else {}
            glb_bindings = detail.glb_data_bindings(document) if document is not None else None

            def arrived_detail(imported, actions, scene_now, graph, arrived):
                pairs = engine_reimport.match(source.snapshot, arrived,
                                              source_name=animation.python_name if importer == "PYTHON" else None)
                inventory = animation.imported_takes(imported, actions, importer, takes, pairs, aliases)
                return (detail.describe(imported, scene_now, graph),
                        detail.sample_poses(inventory, scene_now, source.offsets), inventory.spans,
                        animation.slot_evidence(imported, inventory, source.offsets), pairs)

            arrived, (got_detail, got_poses, got_spans, got_slots, pairs) = engine_reimport.read_back(
                path, fmt, window, extra=arrived_detail, importer=importer, extra_snapshot=True,
                protect_animation=False)
        findings = source.findings + engine_reimport.compare(source.snapshot, arrived, pairs=pairs)
        findings += detail.media_findings(pairs, source.snapshot, arrived,
                                          animation.python_name if importer == "PYTHON" else None,
                                          glb_bindings=glb_bindings)
        findings += detail.compare(pairs, source.detail, got_detail, source.poses, got_poses, source.spans, got_spans)
        findings += engine_reimport_channels.findings(pairs, source.slots, got_slots, source.poses, got_poses)
        file_names = {aliases.get(name, name) for name in takes} if fmt == "FBX" else set(takes.values())
        if file_names - got_spans.keys() - source.spans.keys():
            findings.append(engine_reimport._finding(
                "reimport_clips", "warn", "", "The file lists clips the importer could not read",
                "read-back evidence for each listed clip", "missing clip evidence"))
        for name in sorted(got_spans.keys() - source.spans.keys()):
            findings.append(engine_reimport_channels.with_take(engine_reimport._finding(
                "reimport_take_evidence", "warn", "", "The file has a take without source evidence: %s" % name,
                "source motion evidence for every take", "unmatched take"), name))
        home = os.path.expanduser("~")
        needles = {"home folder": home if home not in {"", "/", "~"} else ""}
        if bpy.data.filepath:
            needles["the .blend's folder"] = os.path.dirname(bpy.data.filepath)
        paths = engine_reimport.local_paths(path, needles)
        fps = scene.render.fps / scene.render.fps_base
        written = {intended: name for name, intended in aliases.items()}
        arrived_clips = [{"name": name, "seconds": round((end - start) / fps, 4)}
                         for name, (start, end) in sorted((written.get(take, take), span)
                                                          for take, span in got_spans.items())]
    except Exception as error:
        report = _not_verified(importer, started, error)
        if source is not None:
            report["findings"].extend(source.findings)
        return report
    if paths:
        findings.append(engine_reimport._finding("path_in_file", "warn", "", "The written file contains paths on "
                                                 "this computer (%s)" % ", ".join(paths), "no local paths",
                                                 ", ".join(paths)))
    if fmt == "GLB":
        try:
            from .gltf_conformance import validate_gltf_file
            conf = validate_gltf_file(path, profile="SPEC_ONLY", enforce_path_guard=False)
            for se in conf.get("spec_errors") or ():
                findings.append(engine_reimport._finding(
                    "gltf_spec_" + str(se["code"]).lower(), "error", "",
                    se["message"], "Khronos glTF 2.0 conformance", se["path"]))
        except Exception as exc:
            findings.append(engine_reimport._finding(
                "gltf_spec_check_error", "warn", "",
                f"glTF conformance check could not complete: {exc}",
                "Khronos glTF 2.0 conformance", path))
    report = {"verified": True, "findings": findings, "importer": importer, "clips": arrived_clips,
              "ms": round((time.perf_counter() - started) * 1000.0, 1)}
    if source.offsets.keys() & got_spans.keys():
        report["motion_sample_offsets"] = detail.POSE_FRAMES
    return report


def export(window, path, request, params=None):
    """Write the engine export of the window's scene at ``path`` and prove it. ``request``: {target, format,
    engine_version?, selection_only?}; ``params``: the engine link's import settings for Godot, when one is open."""
    import bpy
    from .engine_export_files import witness_readback

    phase = "prepare"
    try:
        with preserve(window, object_mode=True, animation=True) as context:
            target = request["target"]
            if request.get("format") == "PROCEDURAL":
                from .motion_package import export_take
                return export_take(context, path, request)
            if request.get("format") in ("VRM", "VRM0"):
                from . import vrm_export
                vrm_fmt = request["format"]
                spec = "1.0" if vrm_fmt == "VRM" else "0.0"
                phase = "write"
                report = vrm_export.export_vrm(
                    window, path, spec_version=spec, selection_only=bool(request.get("selection_only", False)),
                    readback_hook=witness_readback,
                    device_profile=request.get("device_profile"),
                    budget_overrides=request.get("budget_overrides"),
                    project_dir=request.get("project_dir"),
                    config_dir=request.get("config_dir"),
                )
                if report.get("verified") is not True:
                    raise ExportFailure("report")
                return dict(report, target=target, format=vrm_fmt, engine_version=request.get("engine_version"))
            if request.get("format") == "VRMA":
                from . import vrm_export
                phase = "write"
                report = vrm_export.export_vrma(window, path, readback_hook=witness_readback)
                if report.get("verified") is not True:
                    raise ExportFailure("report")
                return dict(report, target=target, format="VRMA", engine_version=request.get("engine_version"))
            fmt = engine_preflight.resolve_format(target, request.get("format", "AUTO"))
            selection_only = bool(request.get("selection_only", False))
            report, facts, options = engine_preflight.run(window, target, fmt, request.get("engine_version"),
                                                          selection_only, params, options=preset(target, fmt, params))
            objects = [bpy.data.objects[name] for name in facts["exported"] if name in bpy.data.objects]
            source, checked = None, None
            started = time.perf_counter()
            try:
                source = _source(context, objects, fmt, options)
            except Exception as error:
                checked = _not_verified(_importer(fmt, target), started, error)
            phase = "write"
            started = time.perf_counter()
            size, skipped_tracks = _write(window, path, fmt, options, selection_only)
            export_ms = round((time.perf_counter() - started) * 1000.0, 1)
            phase = "report"
            artifact_sha256 = None
            decoded_budget = None
            budget_eval = None
            with witness_readback(path, size):
                import hashlib
                with open(path, "rb") as fh:
                    raw_written = fh.read()
                artifact_sha256 = hashlib.sha256(raw_written).hexdigest()
                try:
                    from . import device_budget, device_budget_eval
                    project_dir = request.get("project_dir") or (
                        os.path.dirname(bpy.data.filepath) if bpy.data.filepath else None
                    )
                    config_dir = request.get("config_dir")
                    req_profile = request.get("device_profile")
                    req_overrides = request.get("budget_overrides")
                    if fmt == "GLB":
                        decoded_budget = device_budget.measure_bytes(raw_written)
                    elif fmt == "FBX":
                        decoded_budget = device_budget_eval.measure_scene_objects(
                            objects, file_bytes=size, depsgraph=context.evaluated_depsgraph_get(),
                        )
                    if decoded_budget is not None:
                        budget_eval = device_budget_eval.evaluate_measured(
                            decoded_budget, profile_id=req_profile, budget_overrides=req_overrides,
                            project_dir=project_dir, config_dir=config_dir,
                        )
                except Exception:  # noqa: BLE001
                    decoded_budget = decoded_budget if isinstance(decoded_budget, dict) else None
                    budget_eval = None
                checked = checked or readback(window, path, fmt, target, objects, context.scene, source=source,
                                              _animation_protected=True)
                checked["findings"].extend(skipped_tracks)
                if budget_eval is not None:
                    from . import device_budget_eval
                    checked["findings"].extend(device_budget_eval.warning_findings(budget_eval))
                if target == "ROBLOX":
                    from . import engine_roblox_rules
                    oversize = engine_roblox_rules.file_size_finding(size)
                    if oversize is not None:
                        checked["findings"].append(oversize)
    except UnsupportedMode as error:
        diagnostic("mode", error)
        raise ExportFailure("mode") from None
    except ExportFailure:
        raise
    except Exception as error:
        diagnostic(phase, error)
        raise ExportFailure(phase) from None
    verified = checked["verified"]
    verdict = _worst(report["findings"] + checked["findings"]) if verified is True else "unverified"
    out = {"target": target, "format": fmt, "engine_version": request.get("engine_version"),
           "preset": {key: options[key] for key in sorted(options) if key in PRESETS.get((target, fmt), {})
                      or key in ("apply_scale_options", "bake_anim_use_all_actions", "mesh_smooth_type")},
           "preflight": report, "readback": checked, "verdict": verdict, "verified": verified,
           "exported_objects": len(objects), "bytes": size, "export_ms": export_ms}
    if artifact_sha256:
        out["artifact_sha256"] = artifact_sha256
    if decoded_budget is not None:
        out["decoded_budget"] = decoded_budget
    if budget_eval is not None:
        out["device_budget"] = budget_eval
    return out


def for_agent(report):
    """``report`` as a tool result: the preflight and read-back findings grouped by rule (``engine_findings``)."""
    from .engine_findings import EXAMPLES, summarize
    if report.get("format") == "PROCEDURAL":
        return dict(report, note="Verified the runtime archive and motion data. Bind to the matching skeleton "
                                 "as described in README.txt. Game playback is not tested by this export.")
    if report.get("format") in ("VRM", "VRM0", "VRMA"):
        preflight = summarize((report.get("preflight") or {}).get("findings") or ())
        checked = report.get("readback") or {}
        rb = dict(summarize(checked.get("findings") or ()), importer=checked.get("importer", "VRM"),
                  ms=checked.get("ms", 0.0), clips=[])
        answer = {k: v for k, v in report.items() if k not in {"preflight", "readback"}}
        is_vrma = report.get("format") == "VRMA"
        if report.get("verified") is not True:
            note = ("VRMA verification could not verify the file; inspect readback findings." if is_vrma
                    else "VRM verification could not verify the file; inspect readback findings.")
        elif report.get("verdict") == "errors":
            note = ("VRMA export reported errors; inspect preflight and readback findings." if is_vrma
                    else "VRM export reported errors; inspect preflight and readback findings.")
        elif report.get("verdict") == "warnings":
            note = ("Verified VRMA binary container with warnings; inspect preflight and readback findings." if is_vrma
                    else "Verified VRM binary container with warnings; inspect preflight and readback findings.")
        else:
            note = ("Verified VRMA 1.0 binary container, humanoid animation tracks, expressions, and LookAt." if is_vrma
                    else "Verified VRM binary container, humanoid bones, expressions, MToon materials, and spring bones.")
        answer.update(preflight=preflight, readback=rb, note=note)
        return answer
    preflight = engine_preflight.for_agent(report["preflight"])
    preflight.pop("target", None)
    preflight.pop("format", None)
    checked = report["readback"]
    readback = dict(summarize(checked["findings"]), importer=checked["importer"], ms=checked["ms"],
                    clips=checked["clips"])
    evidence_details = defaultdict(list)
    for finding in checked["findings"]:
        examples = evidence_details[finding["code"], finding["severity"]]
        if len(examples) < EXAMPLES:
            examples.append(finding.get("facts") or {})
    for rule in readback["rules"]:
        for example, facts in zip(rule["examples"], evidence_details[rule["code"], rule["severity"]]):
            example.update({key: facts[key] for key in ("take", "channels", "slot", "track") if key in facts})
    answer = {key: value for key, value in report.items() if key not in {"preflight", "readback"}}
    answer.update(preflight=preflight, readback=readback)
    notes = []
    if report["verified"] is not True:
        notes.append("Read-back was skipped." if report["verified"] == "skipped" else
                     "Read-back could not verify the file.")
    elif report["verdict"] != "clean":
        notes.append("The read-back imports the written file with Blender's importer that reads it as the engine "
                     "does and compares it with the scene. Preflight findings are what the engine's import does "
                     "with the scene. Fix with angelo_engine_fix where fixable, then export again.")
    if limit := checked.get("motion_sample_offsets"):
        readback["motion_sample_offsets"] = limit
        notes.append("Motion was compared at up to %d offsets per take. Motion between those offsets can differ."
                     % limit)
    if notes:
        answer["note"] = " ".join(notes)
    return answer
