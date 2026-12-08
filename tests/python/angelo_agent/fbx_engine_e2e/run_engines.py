# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's engine exports against the real engines' imports (doc/angelo/engine_export.rst, "Engine proof").

    python3 tests/python/angelo_agent/fbx_engine_e2e/run_engines.py --exports DIR --out DIR \\
        [--godot <Godot binary>] [--unity <Unity.app>] [--unreal <UE install folder>]

``DIR`` is ``make_exports.py``'s output: ``<case>.<engine>.fbx`` and ``expected.json``, written by Angelo before any
engine saw a file. Each engine given imports its files with its defaults and reports plain facts (``godot_read.gd``,
``unity/FbxRead.cs``, ``unreal_read.py``); ``grade`` compares them with Angelo's, in terms no engine's axes or
handedness change:

* ``up``: the model's height (Godot and Unity: Y, metres; Unreal: Z, centimetres) against the scene's Z extent, and
  ``plan``: the other two extents, sorted (axes and units);
* ``bones``: each source rig has its own imported skeleton with the same bone names and distances, and no added
  leaf bones (``_end``);
* ``clips``: the expected take names with their lengths (one frame of tolerance);
* ``shape_keys``: every shape key arrives.

Standard library only. The Unreal and Unity runs follow skeleton_engine_e2e/run.py (headless editor, the machine's
own Unity licence; Unreal's crash reporter after exit stopped by PID).
"""

import argparse
import json
import math
import re
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE_KEYS = {"godot": "GODOT", "unity": "UNITY", "unreal": "UNREAL"}
UP = {"godot": 1, "unity": 1, "unreal": 2}          # The engine's up axis.
METRES = {"godot": 1.0, "unity": 1.0, "unreal": 0.01}
SIZE_SHARE = 0.01        # Extents and bone distances agree within 1 % of the model's size...
SIZE_FLOOR = 0.002       # ...and 2 mm.


def _norm(name):
    """A bone or shape key name as the engines keep it: lower case, every run of ``:``, ``.``, ``/``, spaces and
    ``-`` one ``_`` (Godot writes ``mixamorig:Hips`` ``mixamorig_Hips``, Unreal ``Bone.006`` ``Bone_006`` and
    ``arme droite`` ``arme-droite``)."""
    return re.sub(r"[:./\s-]+", "_", name).lower()


def _names(name):
    """The forms an engine may keep ``name`` under: whole, and without a namespace (Unreal drops ``mixamorig:``)."""
    return {_norm(name), _norm(name.rsplit(":", 1)[-1])}


def _box(meshes, metres):
    """The extents of every mesh as the engine draws it: a reader's ``drawn_low``/``drawn_high`` (the vertices with
    the skin and blend shape weights applied) where it gives them, else its ``low``/``high`` box. An engine's own
    culling box counts every blend shape target and, for a skinned mesh, the unskinned mesh."""
    if not meshes:
        return None
    lows = [m["drawn_low"] if "drawn_low" in m else m["low"] for m in meshes]
    highs = [m["drawn_high"] if "drawn_high" in m else m["high"] for m in meshes]
    low = [min(v[i] for v in lows) * metres for i in range(3)]
    high = [max(v[i] for v in highs) * metres for i in range(3)]
    return [h - l for l, h in zip(low, high)]


def _number(value):
    return type(value) in {int, float} and -sys.float_info.max <= value <= sys.float_info.max


def _vector(value):
    return isinstance(value, list) and len(value) == 3 and all(_number(part) for part in value)


def _mesh_bounds(mesh):
    if not isinstance(mesh, dict):
        return False
    prefix = "drawn_" if "drawn_low" in mesh or "drawn_high" in mesh else ""
    low, high = mesh.get(prefix + "low"), mesh.get(prefix + "high")
    return (isinstance(mesh.get("name"), str) and _vector(low) and _vector(high) and all(a <= b for a, b in zip(low, high))
            and isinstance(mesh.get("shape_keys"), list) and all(isinstance(name, str) for name in mesh["shape_keys"]))


def _missing_meshes(engine, expected, arrived, asset_name):
    """Match each expected mesh at most once, allowing engine name normalization and Unreal's asset prefix."""
    available = [_names(mesh["name"]) for mesh in arrived]
    prefix = _norm(asset_name) + "_" if engine == "unreal" and asset_name else ""
    if prefix:
        for names in available:
            names.update(name[len(prefix):] for name in tuple(names) if name.startswith(prefix))
    matches = []
    for name, data in expected:
        aliases = _names(name) | _names(data)
        if prefix and len(expected) == 1:
            aliases.add(prefix[:-1])   # A single mesh may be named after its imported asset.
        matches.append((name, [i for i, names in enumerate(available) if aliases & names]))
    used, missing = set(), []
    for name, candidates in sorted(matches, key=lambda item: len(item[1])):
        match = next((i for i in candidates if i not in used), None)
        if match is None:
            missing.append(name)
        else:
            used.add(match)
    return missing


def _clip_map(clips, *, prefix="", wanted=()):
    if not isinstance(clips, list) or any(not isinstance(clip, dict) or
            not isinstance(clip.get("name"), str) or not _number(clip.get("seconds")) or clip["seconds"] < 0
            for clip in clips):
        return None
    found = {}
    for clip in clips:
        name = _norm(clip["name"].replace("|", "_"))
        if prefix and name not in wanted and name.startswith(prefix):
            name = name[len(prefix):]
        if not name or name in found:
            return None
        found[name] = clip
    return found


def _bone_list(skeletons):
    return (isinstance(skeletons, list) and all(isinstance(skeleton, list) for skeleton in skeletons)
            and all(isinstance(bone, dict) and isinstance(bone.get("name"), str) and _vector(bone.get("head"))
                    for skeleton in skeletons for bone in skeleton))


def _source_geometry(source):
    up, plan = source["up"], source["plan"]
    extents = (up is None and plan is None) or (
        _number(up) and isinstance(plan, list) and len(plan) == 2 and all(_number(v) for v in plan))
    meshes = source["meshes"]
    return (extents and isinstance(meshes, list) and all(
        isinstance(pair, list) and len(pair) == 2 and all(isinstance(name, str) for name in pair) for pair in meshes)
        and isinstance(source["bones"], dict) and all(
            isinstance(bones, dict) and all(_vector(head) for head in bones.values())
            for bones in source["bones"].values())
        and isinstance(source["shape_keys"], list) and all(isinstance(key, str) for key in source["shape_keys"]))


def _extents(engine, expected, extents, tolerance):
    up = UP[engine]
    plan = sorted(extents[i] for i in range(3) if i != up)
    return (abs(extents[up] - expected["up"]) <= tolerance
            and all(abs(a - b) <= tolerance for a, b in zip(plan, expected["plan"]))), extents[up], plan


def _gaps(bones, found):
    """Each matched bone's distance from the first matched bone of the same skeleton."""
    present = [name for name in bones if name in found]
    gaps = []
    if present:
        ref = present[0]
        extent = max(max(b[i] for b in bones.values()) - min(b[i] for b in bones.values()) for i in range(3))
        limit = max(SIZE_FLOOR, SIZE_SHARE * max(extent, 1e-3))
        for name in present[1:]:
            want, have = math.dist(bones[name], bones[ref]), math.dist(found[name], found[ref])
            if abs(want - have) > limit:
                gaps.append((round(abs(want - have), 4), name))
    return gaps


def _one_to_one(candidates):
    """Find distinct matches even when two source names admit some of the same entries."""
    occupied = {}

    def assign(name, tried):
        for index in candidates[name]:
            if index in tried:
                continue
            tried.add(index)
            if index not in occupied or assign(occupied[index], tried):
                occupied[index] = name
                return True
        return False

    for name in sorted(candidates, key=lambda name: len(candidates[name])):
        assign(name, set())
    return {name: index for index, name in occupied.items()}


def _rig_check(bones, posed, skeleton, metres):
    available = [_names(bone["name"]) for bone in skeleton]
    matches = _one_to_one({name: [i for i, aliases in enumerate(available) if _names(name) & aliases]
                           for name in bones})
    found = {name: [v * metres for v in skeleton[index]["head"]] for name, index in matches.items()}
    missing = sorted(bones.keys() - found.keys())
    known = {alias for name in bones for alias in _names(name)}
    leaf = sorted({_norm(bone["name"]) for bone in skeleton if _norm(bone["name"]).endswith("_end")} - known)
    gaps, pose = _gaps(bones, found), "rest"
    if gaps and posed and posed.keys() == bones.keys() and not _gaps(posed, found):
        gaps, pose = [], "default"
    return {"ok": not (missing or gaps or leaf), "pose": pose, "missing": missing[:6], "missing_count": len(missing),
            "leaf_bones": leaf[:6], "moved": sorted(gaps, reverse=True)[:4], "moved_count": len(gaps)}


def _unity_skeletons(got, rig_names):
    """Use skin roots when available. A rig without a skin can still have its own transform subtree."""
    skeletons = got.get("skeletons")
    transforms = got.get("transforms")
    if not isinstance(transforms, list) or not all(isinstance(node, dict) for node in transforms):
        return skeletons
    if skeletons is None and not all(type(node.get("id")) is int for node in transforms):
        return [transforms]   # A prior receipt can evidence at most one rig.
    if not _bone_list(skeletons if skeletons is not None else []):
        return skeletons
    skeletons = list(skeletons or [])
    children = {}
    for node in transforms:
        if type(node.get("id")) is int and type(node.get("parent_id")) is int:
            children.setdefault(node["parent_id"], []).append(node)
    skinned = {bone.get("id") for skeleton in skeletons for bone in skeleton}
    roots = {node["id"] for node in transforms if type(node.get("id")) is int
             and isinstance(node.get("name"), str) and any(_names(node["name"]) & _names(rig) for rig in rig_names)}
    for root in sorted(roots):
        pending, seen, bones = list(children.get(root, ())), {root}, []
        while pending:
            node = pending.pop()
            identity = node["id"]
            if identity in roots or identity in seen:
                continue
            seen.add(identity)
            bones.append(node)
            pending.extend(children.get(identity, ()))
        if bones and not seen & skinned:
            skeletons.append(bones)
    return skeletons


def _skeleton_grade(expected, posed, skeletons, metres):
    if not _bone_list(skeletons):
        return {"ok": False, "error": "bone evidence missing or malformed"}
    checked = {name: [_rig_check(bones, posed.get(name), skeleton, metres) for skeleton in skeletons]
               for name, bones in expected.items()}
    matches = _one_to_one({name: [i for i, result in enumerate(results) if result["ok"]]
                           for name, results in checked.items()})
    missing = sorted(expected.keys() - matches.keys())
    details = {name: dict(checked[name][index], skeleton=index) for name, index in matches.items()}
    for name in missing:
        rejected = [(i, result) for i, result in enumerate(checked[name]) if not result["ok"]]
        if rejected:
            index, result = min(rejected, key=lambda item: (item[1]["missing_count"], len(item[1]["leaf_bones"]),
                                                           item[1]["moved_count"]))
            details[name] = dict(result, candidate=index)
    return {"ok": not missing and len(skeletons) == len(matches), "missing_rigs": missing, "rigs": details,
            "expected": len(expected), "got": len(skeletons)}


def grade(engine, expected, got, asset_name=None):
    """{check: {"ok", ...}} for one file in one engine. The file holds two poses: the rest (bind) pose and the pose
    its nodes are written at (``expected["posed"]``); an engine shows one of them as its imported model (Unity the
    nodes', Godot the rest), so extents and bone distances pass against either, and ``pose`` says which."""
    if not isinstance(got, dict) or "error" in got:
        return {"import": {"ok": False, "error": str(got.get("error") if isinstance(got, dict) else "no result")[-300:]}}
    required = {"up", "plan", "bones", "shape_keys", "meshes", "clips", "fps"}
    if not isinstance(expected, dict) or not required <= expected.keys() or not _source_geometry(expected):
        return {"source_evidence": {"ok": False, "error": "source inventory missing or malformed"}}
    out = {"import": {"ok": True}}
    metres = METRES[engine]
    posed = expected.get("posed") or {}
    meshes = got.get("meshes")
    valid_meshes = isinstance(meshes, list) and all(_mesh_bounds(mesh) for mesh in meshes)
    wanted_meshes = expected["meshes"]
    missing = _missing_meshes(engine, wanted_meshes, meshes if valid_meshes else [], asset_name)
    out["meshes"] = {"ok": valid_meshes and not missing, "expected": len(wanted_meshes), "missing": missing,
                     "got": len(meshes) if isinstance(meshes, list) else None}
    size = max([expected["up"] or 0.0] + (expected["plan"] or []) + [1e-3])
    tolerance = max(SIZE_FLOOR, SIZE_SHARE * size)
    extents = _box(meshes, metres) if valid_meshes else None
    if expected["up"] is not None and extents is None:
        out["up"] = {"ok": False, "expected": expected["up"], "got": None}
        out["plan"] = {"ok": False, "expected": expected["plan"], "got": None}
    if expected["up"] is not None and extents:
        ok, height, plan = _extents(engine, expected, extents, tolerance)
        pose = "rest"
        if not ok and posed.get("up") is not None and _extents(engine, posed, extents, tolerance)[0]:
            ok, pose = True, "default"
        out["up"] = {"ok": ok, "pose": pose, "expected": round(expected["up"], 4), "got": round(height, 4),
                     "posed": round(posed["up"], 4) if posed.get("up") is not None else None}
        out["plan"] = {"ok": ok, "pose": pose, "expected": [round(v, 4) for v in expected["plan"]],
                       "got": [round(v, 4) for v in plan]}
    if expected["bones"]:
        skeletons = _unity_skeletons(got, expected["bones"]) if engine == "unity" else got.get("skeletons")
        out["bones"] = _skeleton_grade(expected["bones"], posed.get("bones") or {}, skeletons, metres)
    wanted = _clip_map(expected["clips"])
    prefix = _norm(asset_name) + "_" if engine == "unreal" and asset_name else ""
    arrived = _clip_map(got.get("clips"), prefix=prefix, wanted=wanted or {})
    fps = expected["fps"]
    if wanted is None or arrived is None or not _number(fps) or fps <= 0:
        out["clips"] = {"ok": False, "error": "clip evidence missing or malformed"}
    else:
        frame = 1.0 / fps + 1e-6
        missing = [wanted[name]["name"] for name in sorted(wanted.keys() - arrived.keys())]
        extra = [arrived[name]["name"] for name in sorted(arrived.keys() - wanted.keys())]
        changed = [wanted[name]["name"] for name in sorted(wanted.keys() & arrived.keys())
                   if abs(wanted[name]["seconds"] - arrived[name]["seconds"]) > frame]
        out["clips"] = {"ok": not (missing or extra or changed), "missing": missing, "unexpected": extra,
                        "length_changed": changed, "expected": list(wanted.values())[:8], "got": list(arrived.values())[:8]}
    if expected["shape_keys"]:
        arrived = {key for mesh in meshes for name in mesh["shape_keys"]
                   for key in _names(name)} if valid_meshes else set()
        lost = [k for k in expected["shape_keys"] if not (_names(k) & arrived)]
        out["shape_keys"] = {"ok": not lost, "lost": lost[:6]}
    return out


# --- Engines -----------------------------------------------------------------------------------------------------

def godot(binary, exports, out):
    project = out / "godot"
    project.mkdir()
    (project / "project.godot").write_text('config_version=5\n\n[application]\n\nconfig/name="fbx"\n', encoding="utf-8")
    for file in exports.glob("*.godot.fbx"):
        shutil.copy2(file, project / file.name)
    report = out / "godot.json"
    with (out / "godot.log").open("w") as log:
        env = dict(os.environ, ANGELO_GODOT_REPORT=str(report))
        for args in (["--import"], ["-s", str(HERE / "godot_read.gd")]):
            subprocess.run([binary, "--headless", "--path", str(project)] + args, env=env, stdout=log,
                           stderr=subprocess.STDOUT, timeout=900)
    return json.loads(report.read_text(encoding="utf-8")) if report.exists() else {"missing": True}


def unity(app, exports, out):
    project = out / "unity"
    for folder in ("Assets/Editor", "Assets/Models", "Packages", "ProjectSettings"):
        (project / folder).mkdir(parents=True)
    (project / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: %s\n" % Path(app).parent.name,
                                                                encoding="utf-8")
    modules = ("imgui", "jsonserialize", "ui", "uielements", "physics", "animation")
    (project / "Packages/manifest.json").write_text(json.dumps({"dependencies": {
        "com.unity.modules." + name: "1.0.0" for name in modules}}, indent=1) + "\n", encoding="utf-8")
    for name in ("FbxRead.cs", "AngeloFbxTests.asmdef"):
        shutil.copy2(HERE / "unity" / name, project / "Assets/Editor" / name)
    for file in exports.glob("*.unity.fbx"):
        shutil.copy2(file, project / "Assets/Models" / file.name)
    report = out / "unity.json"
    subprocess.run([str(Path(app, "Contents/MacOS/Unity")), "-batchmode", "-nographics", "-projectPath",
                    str(project), "-logFile", str(out / "unity.log"), "-executeMethod", "AngeloFbxTests.FbxRead.Run"],
                   env=dict(os.environ, ANGELO_UNITY_REPORT=str(report)), timeout=1800, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    return json.loads(report.read_text(encoding="utf-8")) if report.exists() else {"missing": True}


def unreal(engine, exports, out, work):
    sys.path.insert(0, str(HERE.parent / "skeleton_engine_e2e"))
    from run import UPROJECT, stop_crash_reporters
    project = work / "Fbx"
    (project / "Content/Python").mkdir(parents=True)
    (project / "Fbx.uproject").write_text(json.dumps(dict(UPROJECT, Description="Angelo FBX test"), indent=1),
                                          encoding="utf-8")
    shutil.copy2(HERE / "unreal_read.py", project / "Content/Python/init_unreal.py")
    models = work / "models"
    models.mkdir()
    for file in exports.glob("*.unreal.fbx"):
        shutil.copy2(file, models / file.name)
    home = work / "h"
    home.mkdir()
    base = {key: os.environ[key] for key in ("PATH", "LANG", "TMPDIR", "USER", "LOGNAME", "SHELL") if key in os.environ}
    report = out / "unreal.json"
    env = dict(base, HOME=str(home), CFFIXED_USER_HOME=str(home), ANGELO_UNREAL_MODELS=str(models),
               ANGELO_UNREAL_REPORT=str(report))
    env["UE-LocalDataCachePath"] = str(work / "ddc")
    env["UE-SharedDataCachePath"] = "None"
    editor = Path(engine, "Engine/Binaries/Mac/UnrealEditor.app/Contents/MacOS/UnrealEditor")
    command = [str(editor), str(project / "Fbx.uproject"), "-nullrhi", "-unattended", "-nocrashreports",
               "-nosplash", "-nopause", "-nosound", "-NoLiveCoding", "-log", "-abslog=" + str(work / "unreal.log")]
    try:
        subprocess.run(command, env=env, timeout=2400, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        pass
    stop_crash_reporters(home)
    if (work / "unreal.log").exists():
        shutil.copy2(work / "unreal.log", out / "unreal.log")
    result = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {"missing": True}
    log = (out / "unreal.log").read_text(encoding="utf-8", errors="replace") if (out / "unreal.log").exists() else ""
    result["smoothing_warnings"] = [line.strip()[:200] for line in log.splitlines() if "smoothing" in line.lower()][:10]
    return result


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--exports", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--godot")
    parser.add_argument("--unity")
    parser.add_argument("--unreal")
    parser.add_argument("--regrade", help="grade an earlier run's raw.json again (no engine runs)")
    parser.add_argument("--work", default=str(Path.home() / "afbx.noindex"),
                        help="a short folder for Unreal's project, HOME and cache (deleted afterwards)")
    args = parser.parse_args(argv)
    exports, out = Path(args.exports).resolve(), Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    expected = json.loads((exports / "expected.json").read_text(encoding="utf-8"))
    started, raw = time.monotonic(), {}
    if args.regrade:
        raw = json.loads(Path(args.regrade).read_text(encoding="utf-8"))
    if args.godot:
        raw["godot"] = godot(args.godot, exports, out)
    if args.unity:
        raw["unity"] = unity(args.unity, exports, out)
    if args.unreal:
        work = Path(args.work, time.strftime("%H%M%S")).resolve()   # Unreal refuses a cache path over 119 characters
        work.mkdir(parents=True)
        try:
            raw["unreal"] = unreal(args.unreal, exports, out, work)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    summary = {"engines": {e: r.get("engine") for e, r in raw.items()}, "cases": {}, "counts": {}}
    for case, entry in expected.items():
        for engine, result in raw.items():
            file = "%s.%s.fbx" % (case, engine)
            got = result.get("files", {}).get(file)
            graded = grade(engine, entry["engines"][ENGINE_KEYS[engine]], got, Path(file).stem)
            angelo = entry["engines"][ENGINE_KEYS[engine]]["verdict"]
            summary["cases"].setdefault(case, {})[engine] = {"checks": graded, "angelo_verdict": angelo}
            counts = summary["counts"].setdefault(engine, {"files": 0, "all_ok": 0, "failed_checks": {}})
            counts["files"] += 1
            failed = [name for name, check in graded.items() if not check["ok"]]
            counts["all_ok"] += not failed
            for name in failed:
                counts["failed_checks"][name] = counts["failed_checks"].get(name, 0) + 1
    if "unreal" in raw:
        summary["unreal_smoothing_warnings"] = raw["unreal"].get("smoothing_warnings")
    summary["seconds"] = round(time.monotonic() - started)
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (out / "raw.json").write_text(json.dumps(raw, indent=1), encoding="utf-8")
    print(json.dumps(summary["counts"], indent=1))
    return int(not expected or not raw or any(counts["failed_checks"] for counts in summary["counts"].values()))


if __name__ == "__main__":
    sys.exit(main())
