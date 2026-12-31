# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine tools: what a game engine's importer would do with this scene, its typed fixes, and the engine
export that proves its file. No Blender dependency.

Three deferred tools (``plan_kinds.DEFERRED_TOOLS``), so a turn that never prepares an engine export sends only their
names. ``angelo_engine_check`` is read-only and runs without a card; ``angelo_engine_fix`` changes the scene (one
Undo step) and is approved; ``angelo_engine_export`` writes a file into the workspace and is approved. The behaviour
is in doc/angelo/engine_preflight.rst and doc/angelo/engine_export.rst; the host side is ``engine_check_host``.
"""

from .engine_rules import FIXES, TARGETS
from . import read_only

CHECK, FIX, EXPORT = "angelo_engine_check", "angelo_engine_fix", "angelo_engine_export"
FORMAT_CHOICES = ("AUTO", "GLB", "FBX")
EXPORT_TARGETS = tuple(target for target in TARGETS if target != "WEB")
MAX_FIXES = 32
MAX_SUBJECT = 256
MAX_VERSION = 24
MAX_CODE = 64
MAX_OUTPUT = 1024
EXTENSIONS = {"FBX": ".fbx", "GLB": ".glb", "PROCEDURAL": ".zip", "VRM": ".vrm", "VRM0": ".vrm", "VRMA": ".vrma"}

_COMMON = {
    "target": {"type": "string", "enum": list(TARGETS)},
    "format": {"type": "string", "enum": list(FORMAT_CHOICES)},
    "engine_version": {"type": "string", "minLength": 1, "maxLength": MAX_VERSION},
}
ENGINE_TOOLS = [
    {"name": CHECK,
     "description": (
         "Read-only: what a game engine's importer (GODOT, UNITY, UNREAL, ROBLOX; WEB is Three.js) does with this scene "
         "exported its usual way (format AUTO). Per rule: what it looked for, examples found, engine source, "
         "versions and fixable: the typed fix angelo_engine_fix applies. code: one rule's findings (100 at most)."),
     "inputSchema": {"type": "object", "properties": dict(_COMMON, selection_only={"type": "boolean"},
                                                          code={"type": "string"}),
                     "required": ["target"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": FIX,
     "description": (
         "Apply fixable findings of angelo_engine_check (each by code and subject) in one Undo step. The scene is "
         "checked again first and a finding gone is refused. Returns each change and the findings left."),
     "inputSchema": {"type": "object", "properties": dict(_COMMON, fixes={
         "type": "array", "minItems": 1, "maxItems": MAX_FIXES,
         "items": {"type": "object", "properties": {"code": {"type": "string", "enum": sorted(FIXES)},
                                                    "subject": {"type": "string", "maxLength": MAX_SUBJECT}},
                   "required": ["code", "subject"], "additionalProperties": False}}),
                     "required": ["target", "fixes"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": EXPORT,
     "description": (
         "Export with the engine's preset to output (workspace-relative; default engine/<target>.<ext>; a taken "
         "name gets the next free one), then read it back against the scene. Findings grouped as "
         "angelo_engine_check's. PROCEDURAL exports the active Pose Connector humanoid take and game runtime "
         "source as a ZIP for a matching skeleton. VRM / VRM0 export a verified VRM 1.0 or VRM 0.x humanoid avatar; "
         "VRMA exports a verified VRM Animation (.vrma) clip."),
     "inputSchema": {"type": "object", "properties": dict(
         _COMMON, target={"type": "string", "enum": list(EXPORT_TARGETS)},
         format={"type": "string", "enum": [*FORMAT_CHOICES, "PROCEDURAL", "VRM", "VRM0", "VRMA"]},
         selection_only={"type": "boolean"}, output={
         "type": "string", "minLength": 1, "maxLength": MAX_OUTPUT}),
                     "required": ["target"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
]
ENGINE_NAMES = frozenset(tool["name"] for tool in ENGINE_TOOLS)


def _common(args):
    target = args.get("target")
    if target not in TARGETS:
        raise ValueError("target must be one of " + ", ".join(TARGETS))
    fmt = args.get("format", "AUTO")
    if fmt not in FORMAT_CHOICES:
        raise ValueError("format must be AUTO, GLB or FBX")
    from .engine_rules import TARGET_FORMATS
    if fmt != "AUTO" and fmt not in TARGET_FORMATS[target]:
        raise ValueError("%s takes %s" % (target, " or ".join(TARGET_FORMATS[target])))
    version = args.get("engine_version")
    if version is not None and (not isinstance(version, str) or not version.strip() or len(version) > MAX_VERSION
                                or any(ord(c) < 32 for c in version)):
        raise ValueError("engine_version must be a short version such as 4.7 or 6000.5")
    request = {"target": target, "format": fmt}
    if version is not None:
        request["engine_version"] = version.strip()
    return request


def validate_engine(name, args):
    """The canonical arguments of an engine preflight call; ValueError for any that is not valid."""
    if name == CHECK:
        request = _common(args)
        selection = args.get("selection_only", False)
        if not isinstance(selection, bool):
            raise ValueError("selection_only must be true or false")
        request = dict(request, selection_only=selection)
        code = args.get("code")
        if code is not None:
            from .engine_rules import RULES
            if not isinstance(code, str) or len(code) > MAX_CODE or code not in RULES:
                raise ValueError("code must be a rule code from a finding")
            request["code"] = code
        return request
    if name == FIX:
        request = _common(args)
        fixes = args.get("fixes")
        if not isinstance(fixes, list) or not 1 <= len(fixes) <= MAX_FIXES:
            raise ValueError("fixes must list 1 to %d findings" % MAX_FIXES)
        chosen = []
        for item in fixes:
            if not isinstance(item, dict) or set(item) - {"code", "subject"}:
                raise ValueError("each fix is {code, subject}")
            code, subject = item.get("code"), item.get("subject")
            if code not in FIXES:
                raise ValueError("%s has no typed fix" % code)
            if not isinstance(subject, str) or len(subject) > MAX_SUBJECT:
                raise ValueError("subject must be the finding's subject")
            if (code, subject) not in chosen:
                chosen.append((code, subject))
        return dict(request, fixes=[{"code": code, "subject": subject} for code, subject in chosen])
    if name == EXPORT:
        raw_fmt = args.get("format")
        special = raw_fmt in ("PROCEDURAL", "VRM", "VRM0", "VRMA")
        request = _common(dict(args, format="AUTO") if special else args)
        if request["target"] not in EXPORT_TARGETS:
            raise ValueError("For the web use angelo_web_export")
        selection = args.get("selection_only", False)
        if not isinstance(selection, bool):
            raise ValueError("selection_only must be true or false")
        if raw_fmt == "PROCEDURAL":
            default = "engine/" + request["target"].lower() + "-motion.zip"
            return dict(request, format="PROCEDURAL", selection_only=selection,
                        output=_output(args.get("output", default), EXTENSIONS["PROCEDURAL"]))
        if raw_fmt in ("VRM", "VRM0", "VRMA"):
            default = (
                "engine/avatar.vrm" if raw_fmt == "VRM"
                else ("engine/avatar-vrm0.vrm" if raw_fmt == "VRM0" else "engine/animation.vrma")
            )
            return dict(request, format=raw_fmt, selection_only=selection,
                        output=_output(args.get("output", default), EXTENSIONS[raw_fmt]))
        from .engine_rules import TARGET_FORMATS
        fmt = request["format"] if request["format"] != "AUTO" else DEFAULT_FORMAT[request["target"]]
        if fmt not in TARGET_FORMATS[request["target"]]:
            raise ValueError("%s takes %s" % (request["target"], " or ".join(TARGET_FORMATS[request["target"]])))
        default = "engine/%s%s" % (request["target"].lower(), EXTENSIONS[fmt])
        return dict(request, format=fmt, selection_only=selection,
                    output=_output(args.get("output", default), EXTENSIONS[fmt]))
    raise ValueError("Unknown engine preflight tool")


# What AUTO means for an engine export: the format the engine's own pipeline reads best (Godot & Roblox: glTF, their
# recommended format; Unity: FBX; Unreal: FBX, the format its skeletal pipeline is built on).
DEFAULT_FORMAT = {"GODOT": "GLB", "UNITY": "FBX", "UNREAL": "FBX", "ROBLOX": "GLB", "VRCHAT": "FBX"}


def _output(value, extension):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_OUTPUT or any(ord(c) < 32 for c in value):
        raise ValueError("output must be a printable workspace-relative path of at most %d characters" % MAX_OUTPUT)
    output = value.strip().replace("\\", "/").rstrip("/")
    if output.startswith("/") or ":" in output.split("/", 1)[0] or ".." in output.split("/"):
        raise ValueError("output must be relative to the workspace, without .. or a drive")
    return output if output.lower().endswith(extension) else output + extension

# The validators above read these as registered, read only (read_only.seal; the tools' schemas keep the originals).
read_only.seal(globals(), 'FIXES', 'DEFAULT_FORMAT', 'EXTENSIONS')
