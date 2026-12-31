# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed read-only visual observation contract. No Blender dependency.

``angelo_view`` returns actual native pixels of the bound scene without changing scene data,
selection, mode, frame or the artist's viewport. Each ``views`` item chooses a camera: named axis
(incl. 45-deg FRONT_LEFT/FRONT_RIGHT/BACK_LEFT/BACK_RIGHT), FIT, SCENE_CAMERA, earlier view_id
(REUSE), or free camera (``location``, ``look_at``, optional ``reference`` + ``compare``
PAIR/OVERLAY/OUTLINE/HEATMAP). SOLID/WIREFRAME/MATCAP/CURVATURE/MATERIAL/LIT draw the viewport;
DEPTH/WEIGHT/SILHOUETTE are host-drawn; RENDERED runs F12 or shows an existing ``image`` source
(job ID, LAST_JOB, RENDER_RESULT, IMAGE:<name>, UV, EDITOR, WEB); ``frames`` makes a motion strip;
``sheet``, ``isolate``, ``against``, ``annotate`` and ``crop`` provide diagnostic QA views.
"""

import json
import math
import re
import uuid

from .scene_spec import HANDLE, HANDLE_PATTERN
from .view_framing import (ADAPTIVE_RESOLUTION_ENV, DETAIL_RESOLUTION, LAYOUT_RESOLUTION, LAYOUT_SHADINGS,  # noqa: F401
                           LOOK_RESOLUTION, adaptive_resolution, adaptive_resolution_enabled, default_resolution)

TOOL_NAME = "angelo_view"
AXES = ("FRONT", "BACK", "LEFT", "RIGHT", "FRONT_LEFT", "FRONT_RIGHT", "BACK_LEFT", "BACK_RIGHT",
        "TOP", "BOTTOM", "ISO")
FIT = "FIT"
SCENE_CAMERA = "SCENE_CAMERA"
FRAMINGS = AXES + (FIT, SCENE_CAMERA)
LIT, RENDERED, ATTRIBUTE, WEIGHT = "LIT", "RENDERED", "ATTRIBUTE", "WEIGHT"
UV_CHECKER = "UV_CHECKER"
MATCAP, CURVATURE, DEPTH, SILHOUETTE = "MATCAP", "CURVATURE", "DEPTH", "SILHOUETTE"
SHADINGS = ("SOLID", "WIREFRAME", MATCAP, CURVATURE, "MATERIAL", ATTRIBUTE, UV_CHECKER, WEIGHT, DEPTH,
            SILHOUETTE, LIT, RENDERED)
RESOLUTIONS = (256, 384, 512, 768, 1024)
MAX_TARGETS = 16
MAX_VIEWS = 3
# A free camera (``CAMERA`` framing, view_framing.free_camera): a views item {location, look_at, lens |
# ortho_scale}, drawn from matrices like an axis view, so no camera object is made. With ``reference`` (an
# image attached to this conversation) its picture is that image beside the view (view_compare); a call of
# such pairs only may have MAX_PAIRS of them, each one picture of the request's budget (claude_evidence).
CAMERA = "CAMERA"
MAX_PAIRS = 6
MAX_SHEET_VIEWS = 12
MAX_COORDINATE = 1e6
LENS_MM = (1.0, 5000.0)          # action_camera_light_spec.CAMERA_FIELDS' bounds for a camera's lens and scale.
ORTHO_SCALE = (0.001, 100000.0)
DEFAULT_LENS_MM = 50.0           # Blender's new camera.
ROLL_DEG = (-180.0, 180.0)
_CAMERA_FIELDS = frozenset({"camera", "axis", "location", "look_at", "lens", "ortho_scale", "roll_deg", "reference", "compare"})
# How a reference is shown with its view (view_compare): beside it, over it, outlines with distances, or diff heatmap.
PAIR, OVERLAY, OUTLINE, HEATMAP = "PAIR", "OVERLAY", "OUTLINE", "HEATMAP"
COMPARES = (PAIR, OVERLAY, OUTLINE, HEATMAP)
# Bounds, three coordinates, field names and the reference's existence are checked by the host (_camera_item),
# whose one-line refusals cost a model less than a plan schema's (plan_schema.without_lengths).
_VECTOR = {"type": "array", "items": {"type": "number"}}
CAMERA_ITEM = {"type": "object", "properties": {
    "camera": {"enum": [SCENE_CAMERA]}, "axis": {"type": "string"},
    "location": _VECTOR, "look_at": _VECTOR, "lens": {"type": "number"}, "ortho_scale": {"type": "number"},
    "roll_deg": {"type": "number"},
    "reference": {"type": "string"}, "compare": {"type": "string", "enum": list(COMPARES)}}}
# Read by every runtime: Claude's plan carries schemas without tool descriptions, and Codex shows a field's
# description where it shows no item's.
VIEWS_NOTE = ("1-3, 2-%d sheet, or up to %d with reference: free (location, look_at, Z up, roll_deg, straight down: as TOP; "
              "lens/36 mm sensor default %d or ortho_scale; render aspect) or camera=SCENE_CAMERA. "
              "reference: reference_id (left; OVERLAY: half over the view; OUTLINE (targets): outlines and their distances; HEATMAP)."
              % (MAX_SHEET_VIEWS, MAX_PAIRS, DEFAULT_LENS_MM))
# What a RENDERED look may cost, stated in the description below and enforced by view_render: the samples
# of one look, its wall-clock budget, and the rendering a single request may spend on looks in all.
RENDER_SAMPLES = 32
RENDER_SECONDS = 120
RENDER_REQUEST_SECONDS = 360
# ``image``: an existing picture instead of a render. A job ID (job_spec.JOB_ID, repeated so this contract
# imports no job module), this conversation's latest render, or Blender's Render Result.
# ``image`` may add ``:<name>`` to a source (view_sources.rst): the data-block of IMAGE, the texture of UV.
# EDITOR: the window as the person sees it, or with ``:<type>`` one editor.
RENDER_RESULT, LAST_JOB, IMAGE_DATA, UV, EDITOR = "RENDER_RESULT", "LAST_JOB", "IMAGE", "UV", "EDITOR"
WEB = "WEB"   # A page as the browser shows it: the web link's page, else the live web preview (web_link.rst,
# web_export.rst; described by angelo_engine_link_status and angelo_web_preview).
JOB = r"^j[1-9][0-9]{0,8}$"
IMAGE = r"^(RENDER_RESULT|LAST_JOB|j[1-9][0-9]{0,8}|IMAGE|UV|EDITOR|WEB)(:.+)?$"
# Sources that show current state, made by view_finished's SOURCES like any picture, never a job to wait for.
CURRENT_SOURCES = (IMAGE_DATA, UV, EDITOR, WEB)
# Their pictures' framings, and a strip's: receipts count them as pictures of the scene now, not of a render.
CURRENT_FRAMINGS = ("IMAGE_DATA", "UV_LAYOUT", "EDITOR", "STRIP", "WEB_PREVIEW", "CONTACT_SHEET")
WAIT_SECONDS = 600  # Per request, shared by every pending render-job view.
# ``region``: [left, top, right, bottom], fractions of the frame from its top-left corner. Its shorter side
# is at least MIN_REGION of the frame, so a part is never a few pixels.
MIN_REGION = 1 / 64
MAX_FRAME = 1048574  # Blender's last frame.
# ``frames``: a strip of one viewport look over 2 to 8 frames (view_motion), never a render or WEIGHT.
MIN_FRAMES, MAX_FRAMES = 2, 8
STRIP_SHADINGS = ("SOLID", "WIREFRAME", "MATERIAL", ATTRIBUTE, LIT)
# ``file``: one output of a job, exactly as its receipt names it (job_store.output_file_name compares it with
# the reported names, so it is never a path of the model's making). validate_view enforces the length: a
# Claude plan's schema carries none.
MAX_FILE = 200

VIEW_TOOLS = [{
    "name": TOOL_NAME,
    "description": (
        "Read-only views: sheets (2-12), SILHOUETTE, isolate, diff against, HOTSPOT. No data/selection/mode/frame/viewport edits. targets=observed "
        "handles (empty=all visible; visible objects occlude, nearer geometry clips). views: FRONT/BACK/LEFT/RIGHT/TOP/"
        "BOTTOM/ISO/45-deg (fitted ortho; FRONT looks along +Y), FIT (viewport dir), SCENE_CAMERA, prior view_id, or free camera (views). "
        "SOLID/WIREFRAME/MATCAP (clay)/CURVATURE (cavity)=fixed Workbench; MATERIAL=EEVEE Material Preview with "
        "built-in HDRI (no scene lights); LIT is the same EEVEE draw with the scene's own lights and world (a quick "
        "approximation for Cycles; first MATERIAL/LIT may compile shaders). RENDERED (views [\"SCENE_CAMERA\"] only) "
        "renders as F12 renders it: its own engine, camera, lights, world, volumes, compositing & render modifiers, "
        "in the scene's view transform, at 384/512 and at most %d samples (Cycles denoised); cancellable, seconds on "
        "light scenes, about %d s on a heavy one (stopped there once it has samples; partial image says so), %d s of "
        "looks per request, never repeated after an edit. Judge lighting/atmosphere/final look & report what you saw "
        "instead of calling them unverified. Its result says how long it took and how much of that was preparing the "
        "scene: on a heavy scene iterate with LIT and render at checkpoints. region [left, top, right, bottom] "
        "(fractions of the frame from its top-left corner) renders that part at up to the scene's full resolution. "
        "With image, RENDERED shows an existing picture (downscaled/region up to full size): a job ID or LAST_JOB "
        "(the latest render), waiting for render jobs still running (RENDER_STILL file, one frame of a "
        "RENDER_ANIMATION chosen with frame (or 2-8 with frames), or with file one of the job's outputs as it names them: stereo, File "
        "Output, a UDIM tile, a baked map) or RENDER_RESULT (Blender's current Render Result). Without file only the "
        "combined image is shown: no separate passes, layers, stereo views or video (multilayer pass: <source>:<pass> "
        "e.g. Depth, Normal, CryptoObject00 or <layer>.<pass>). OpenEXR is shown as an 8-bit preview in the scene's "
        "view transform (a non-colour map as its stored values, with none), transparent pixels over a grey checkerboard. "
        "image IMAGE:<name>=in-memory datablock; UV (1 mesh)=active UV/texture; ATTRIBUTE=colour attr; UV_CHECKER=UV color grid; "
        "DEPTH (targets, isolated)=near-white/far-dark; SILHOUETTE=pure B&W geometric mask (isolated to targets when given); "
        "WEIGHT (targets, isolated)=group weights (blue/green/red, black=unassigned); "
        "EDITOR/EDITOR:<type>=active/largest editor. frames (2-8 ints, 1 view)=strip. sheet=true packs 2-12 views "
        "(incl. 45-deg FRONT_LEFT/FRONT_RIGHT/BACK_LEFT/BACK_RIGHT, uniform turnaround scale) into 1 labeled contact sheet. "
        "isolate=true draws only targets (lights kept). against=prior view_id (or {view_id,mode:STRIP|HEATMAP|PAIR}) returns "
        "before/after diff heatmap (or silhouette IoU) & hotspots; compare HEATMAP diffs against reference (supports axis+reference). "
        "annotate/crop add HUD overlays or zoom cells ('A1'-'D4', target, or 'HOTSPOT'/'HOTSPOT:1-3'). "
        "Returns revisions, cameras, epoch, uncertainty; view_ids expire on load/Undo/Redo/restart."
        % (RENDER_SAMPLES, RENDER_SECONDS, RENDER_REQUEST_SECONDS)),
    "inputSchema": {
        "type": "object",
        "properties": {
            "targets": {"type": "array", "items": HANDLE, "maxItems": MAX_TARGETS,
                        "uniqueItems": True, "default": []},
            "views": {"type": "array", "minItems": 1, "maxItems": MAX_SHEET_VIEWS, "uniqueItems": True,
                      "description": VIEWS_NOTE,
                      "items": {"anyOf": [{"type": "string", "enum": list(FRAMINGS)},
                                          {"type": "string", "format": "uuid"}, CAMERA_ITEM]}},
            "shading": {"type": "string", "enum": list(SHADINGS), "default": "SOLID"},
            "resolution": {"type": "integer", "enum": list(RESOLUTIONS)},
            "image": {"type": "string", "pattern": IMAGE},
            "group": {"type": "string"},
            "file": {"type": "string", "maxLength": MAX_FILE},
            "region": {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1},
                       "minItems": 4, "maxItems": 4},
            "frame": {"type": "integer", "minimum": -MAX_FRAME, "maximum": MAX_FRAME},
            # Frame numbers and the least count are checked by the host (_check_frames): the schema stays compact.
            "frames": {"type": "array", "items": {"type": "integer"}, "maxItems": MAX_FRAMES},
            "annotate": {"type": "array", "items": {"type": "string"}},
            "crop": {"anyOf": [{"type": "string"}, {"type": "object"}]},
            "sheet": {"type": "boolean"},
            "isolate": {"type": "boolean"},
            "against": {"anyOf": [{"type": "string"}, {"type": "object"}]},
        },
        "required": ["views"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
}]
VIEW_NAMES = frozenset(tool["name"] for tool in VIEW_TOOLS)
_PROPERTIES = frozenset(VIEW_TOOLS[0]["inputSchema"]["properties"])


def framing_kind(view):
    """AXIS, FIT, SCENE_CAMERA, CAMERA (a free camera) or REUSE for one validated views item."""
    if type(view) is dict:
        return SCENE_CAMERA if view.get("camera") == SCENE_CAMERA else CAMERA
    if view in AXES:
        return "AXIS"
    if view in (FIT, SCENE_CAMERA):
        return view
    return "REUSE"


def _bounded(value, low, high):
    """Whether ``value`` is an int or a finite float from ``low`` to ``high``; an int of any size compares exactly
    (math.isfinite and float() would raise OverflowError on one past a float's range)."""
    return (type(value) is int or type(value) is float and math.isfinite(value)) and low <= value <= high


def _number(value, low, high, what):
    if not _bounded(value, low, high):
        raise ValueError("%s is a number from %g to %g" % (what, low, high))
    return float(value)


def _camera_item(value, index, where=None, fields=_CAMERA_FIELDS):
    """A validated free camera or SCENE_CAMERA reference object with defaults filled (ValueError naming the field)."""
    where = where or "views[%d]" % index
    unknown = sorted(set(value) - fields, key=str)
    if unknown:
        raise ValueError("%s has unknown field %s: a free camera takes location, look_at, lens or ortho_scale, "
                         "roll_deg, and reference (or camera SCENE_CAMERA with reference)"
                         % (where, str(unknown[0])[:40]))
    item = {}
    if "camera" in value:
        if value["camera"] != SCENE_CAMERA:
            raise ValueError("%s.camera must be %s" % (where, SCENE_CAMERA))
        extra = sorted(set(value) - ({"camera", "reference", "compare"} & fields), key=str)
        if extra:
            raise ValueError("%s with camera %s has unexpected field %s" % (where, SCENE_CAMERA, str(extra[0])[:40]))
        item["camera"] = SCENE_CAMERA
    elif "axis" in value:
        if type(value["axis"]) is not str or value["axis"] not in AXES:
            raise ValueError("%s.axis must be a named axis (%s)" % (where, ", ".join(AXES)))
        extra = sorted(set(value) - ({"axis", "reference", "compare"} & fields), key=str)
        if extra:
            raise ValueError("%s with axis has unexpected field %s" % (where, str(extra[0])[:40]))
        item["axis"] = value["axis"]
    else:
        for field in ("location", "look_at"):
            point = value.get(field)
            if type(point) is not list or len(point) != 3 or not all(_bounded(v, -MAX_COORDINATE, MAX_COORDINATE) for v in point):
                raise ValueError("%s.%s is [x, y, z]: three finite world coordinates of at most %g" % (where, field, MAX_COORDINATE))
            item[field] = [float(v) + 0.0 for v in point]   # -0.0 is 0.0: the same camera, a repeated view.
        if math.dist(item["location"], item["look_at"]) < 1e-4:
            raise ValueError("%s.look_at must be at least 0.0001 from location: the camera looks from location toward it" % where)
        if "lens" in value and "ortho_scale" in value:
            raise ValueError("%s has lens and ortho_scale: give lens (perspective, mm) or ortho_scale (orthographic), not both" % where)
        if "ortho_scale" in value:
            item["ortho_scale"] = _number(value["ortho_scale"], *ORTHO_SCALE, where + ".ortho_scale (world units)")
        else:
            item["lens"] = _number(value.get("lens", DEFAULT_LENS_MM), *LENS_MM, where + ".lens (mm)")
        if "roll_deg" in value:
            roll = _number(value["roll_deg"], *ROLL_DEG, where + ".roll_deg (degrees)") + 0.0
            if roll != 0.0:
                item["roll_deg"] = roll
    if "reference" in value:
        try:
            item["reference"] = str(uuid.UUID(value["reference"]))
        except (ValueError, AttributeError, TypeError):
            raise ValueError("%s.reference is the reference_id of an image attached to this conversation" % where) from None
    elif item.get("camera") == SCENE_CAMERA and "compare" not in value:
        raise ValueError("%s with camera %s requires reference (pass \"%s\" directly without a reference)" % (where, SCENE_CAMERA, SCENE_CAMERA))
    elif "axis" in item:
        raise ValueError("%s with axis requires reference (pass \"%s\" directly without a reference)" % (where, item["axis"]))
    if "compare" in value:
        if type(value["compare"]) is not str or value["compare"] not in COMPARES:
            raise ValueError("%s.compare is PAIR (beside), OVERLAY (over), OUTLINE (outlines and distances) or HEATMAP" % where)
        if "reference" not in item:
            raise ValueError("%s.compare shows a reference with this view: give reference too" % where)
        if value["compare"] != PAIR:
            item["compare"] = value["compare"]
    return item


def _view_item(value, index):
    if type(value) is dict:
        return _camera_item(value, index)
    if type(value) is not str:
        raise ValueError("Each view is an axis name, FIT, SCENE_CAMERA, an earlier view_id or a free camera "
                         "object")
    if value == CAMERA:
        return SCENE_CAMERA
    if value in FRAMINGS:
        return value
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError):
        raise ValueError("Each view is an axis name, FIT, SCENE_CAMERA, an earlier view_id or a free camera "
                         "object") from None


def _identity(view):
    """A hashable identity of a validated views item, so repeated items are found."""
    return json.dumps(view, sort_keys=True) if type(view) is dict else view


def check_region(value):
    """A validated region as four floats (ValueError otherwise)."""
    if type(value) is not list or len(value) != 4 or not all(_bounded(item, -1e300, 1e300) for item in value):
        raise ValueError("region is [left, top, right, bottom]: four fractions of the frame from its top-left corner")
    left, top, right, bottom = (float(item) for item in value)
    if not (0.0 <= left < right <= 1.0 and 0.0 <= top < bottom <= 1.0):
        raise ValueError("region needs 0 <= left < right <= 1 and 0 <= top < bottom <= 1 (fractions of the frame "
                         "from its top-left corner)")
    if min(right - left, bottom - top) < MIN_REGION:
        raise ValueError("region is too thin: each side is at least 1/64 of the frame")
    return [left, top, right, bottom]


def split_image(value):
    """``(source, name)`` of a validated ``image``: ``name`` is the part after the first colon, or None."""
    source, colon, name = value.partition(":")
    return source, (name if colon else None)


def is_job_source(source):
    """Whether an ``image`` source names a job of this conversation (its ID or LAST_JOB)."""
    return source == LAST_JOB or re.fullmatch(JOB, source) is not None


def _printable(value, what):
    if type(value) is not str or not value or len(value) > MAX_FILE or any(ord(c) < 32 for c in value):
        raise ValueError("%s is at most %d printable characters (this one has %d)"
                         % (what, MAX_FILE, len(value) if type(value) is str else 0))
    return value


def _check_image(value, checked):
    """Validate ``image`` against the other checked arguments; returns it unchanged (validation is idempotent)."""
    if type(value) is not str or re.fullmatch(IMAGE, value) is None:
        raise ValueError("image is RENDER_RESULT, LAST_JOB or the ID of a render job such as j3, or IMAGE:<image "
                         "name>, UV or EDITOR")
    if checked["shading"] != RENDERED:
        raise ValueError("image shows an existing picture: use it with RENDERED shading and views [\"SCENE_CAMERA\"]")
    source, name = split_image(value)
    if name is not None:
        _printable(name, "The name after the colon in image")
    if source == IMAGE_DATA and name is None:
        raise ValueError("IMAGE:<name> names one Image data-block, such as IMAGE:Albedo")
    if source == WEB and name is not None:
        raise ValueError("WEB shows the whole live web preview; it takes no name")
    if source == UV and len(checked["targets"]) != 1:
        raise ValueError("UV shows one mesh's UV layout: pass that mesh's handle as the only target")
    return value  # After the colon: the data-block, texture, editor type, or a render's [layer.]pass.


def _check_frames(frames, checked):
    if (type(frames) is not list or not MIN_FRAMES <= len(frames) <= MAX_FRAMES
            or any(type(frame) is not int or not -MAX_FRAME <= frame <= MAX_FRAME for frame in frames)):
        raise ValueError("frames is a list of 2 to 8 frame numbers")
    if len(set(frames)) != len(frames):
        raise ValueError("Repeated frame in frames")
    if len(checked["views"]) != 1:
        raise ValueError("frames makes one strip from one views item")
    if "image" in checked:
        source, suffix = split_image(checked["image"])
        if not is_job_source(source):
            raise ValueError("frames with image shows a strip from a RENDER_ANIMATION job: pass that job's ID or "
                             "LAST_JOB as image")
        if suffix is not None:
            raise ValueError("frames shows the combined output of a render job; leave the :<pass> suffix out")
        return list(frames)
    if checked["shading"] not in STRIP_SHADINGS:
        raise ValueError("frames draws one viewport look over frames: use SOLID, WIREFRAME, MATERIAL, ATTRIBUTE or LIT "
                         "(a RENDER_ANIMATION job's frames are shown with image and frame or frames)")
    return list(frames)


def validate_view(name, args, *, adaptive=None):
    """Validate standalone and return normalized arguments with defaults filled."""
    if name not in VIEW_NAMES or type(args) is not dict:
        raise ValueError("Unknown view tool or non-object arguments")
    if set(args) - _PROPERTIES or "views" not in args:
        raise ValueError("Unexpected or missing view argument")
    targets = args.get("targets", [])
    if type(targets) is not list or len(targets) > MAX_TARGETS:
        raise ValueError(f"Choose at most {MAX_TARGETS} observed object handles")
    for handle in targets:
        if type(handle) is not str or re.fullmatch(HANDLE_PATTERN, handle) is None:
            raise ValueError("Targets must be exact observed scene object handles; search the scene first")
    if len(set(targets)) != len(targets):
        raise ValueError("Repeated view target")
    views = args["views"]
    if type(views) is not list or not 1 <= len(views) <= MAX_SHEET_VIEWS:
        raise ValueError(f"Request 1-{MAX_VIEWS} views per call, 2-{MAX_SHEET_VIEWS} with sheet=true, "
                         f"or 1-{MAX_PAIRS} reference cameras")
    views = [_view_item(view, index) for index, view in enumerate(views)]
    sheet_req = args.get("sheet") is True
    all_ref = all(type(view) is dict and "reference" in view for view in views)
    if len(views) > MAX_VIEWS and not sheet_req and not (all_ref and len(views) <= MAX_PAIRS):
        raise ValueError(f"Request 1-{MAX_VIEWS} views per call; 2-{MAX_SHEET_VIEWS} requires sheet=true, "
                         f"or up to {MAX_PAIRS} cameras that all have reference (this call has {len(views)} views)")
    if len({_identity(view) for view in views}) != len(views):
        raise ValueError("Repeated view")
    shading = args.get("shading", "SOLID")
    if type(shading) is not str or shading not in SHADINGS:
        raise ValueError("Choose SOLID, WIREFRAME, MATCAP, CURVATURE, MATERIAL, ATTRIBUTE, UV_CHECKER, WEIGHT, DEPTH, "
                         "SILHOUETTE, LIT or RENDERED shading")
    resolution = default_resolution(args, views, shading, adaptive)
    if type(resolution) is not int or resolution not in RESOLUTIONS:
        raise ValueError("Choose a view resolution of 256, 384, 512, 768 or 1024 pixels")
    checked = {"targets": list(targets), "views": views, "shading": shading, "resolution": resolution}
    if shading == RENDERED and views != [SCENE_CAMERA] and rendered_split(args) is None:
        raise ValueError(RENDERED_CAMERA)
    if "image" in args:
        checked["image"] = _check_image(args["image"], checked)
    source = split_image(checked["image"])[0] if "image" in checked else ""
    if shading == WEIGHT and not targets:
        raise ValueError("WEIGHT draws the vertex weights of mesh targets: pass their observed handles")
    if shading == DEPTH and not targets:
        raise ValueError("DEPTH draws only the targets' distance from the camera: pass their observed handles")
    if not targets and any(type(view) is dict and view.get("compare") == OUTLINE for view in views):
        raise ValueError("compare OUTLINE outlines the targets: pass their observed handles")
    if "group" in args:
        if shading != WEIGHT:
            raise ValueError("group names the vertex group WEIGHT shading draws")
        checked["group"] = _printable(args["group"], "group (a vertex group's name)")
    if "frames" in args:
        checked["frames"] = _check_frames(args["frames"], checked)
        if any(type(view) is dict and "reference" in view for view in views):
            raise ValueError("views[0].reference pairs one view with an image; frames makes one strip of several "
                             "frames: use reference or frames, not both")
    if "file" in args:
        name = args["file"]
        if type(name) is not str or not name or len(name) > MAX_FILE or any(ord(c) < 32 for c in name):
            raise ValueError("file is one output of a finished job as its outputs name it: at most %d printable "
                             "characters (this one has %d)" % (MAX_FILE, len(name) if type(name) is str else 0))
        if not is_job_source(source):
            raise ValueError("file names one output of a job: pass that job's ID or LAST_JOB as image")
        checked["file"] = name
    if "region" in args:
        if shading != RENDERED:
            raise ValueError("region is a part of the rendered frame: use it with RENDERED shading (a viewport view "
                             "is framed by its targets instead)")
        checked["region"] = check_region(args["region"])
    if "frame" in args:
        if "frames" in checked:
            raise ValueError("Pass frame for one frame or frames for a strip of 2 to 8 frames, not both")
        frame = args["frame"]
        if type(frame) is not int or not -MAX_FRAME <= frame <= MAX_FRAME:
            raise ValueError("frame is the number of one frame of a finished animation job")
        if not is_job_source(source):
            raise ValueError("frame chooses one frame of a RENDER_ANIMATION job: pass that job's ID or LAST_JOB as "
                             "image (a look renders the current frame)")
        checked["frame"] = frame
    if "annotate" in args:
        from . import view_diagnostics
        checked["annotate"] = view_diagnostics.validate_annotate(args["annotate"])
    if "crop" in args:
        from . import view_diagnostics
        checked["crop"] = view_diagnostics.validate_crop(args["crop"])
        if "frames" in checked:
            raise ValueError("crop cannot be combined with frames strips")
        if shading == RENDERED and isinstance(checked["crop"], dict) and "hotspot" in checked["crop"]:
            raise ValueError("crop='HOTSPOT' requires a viewport diff (against or reference compare), not RENDERED")
    if "sheet" in args or "isolate" in args or "against" in args:
        from . import view_diag_math
        if "sheet" in args and view_diag_math.validate_sheet(args["sheet"], views, checked):
            checked["sheet"] = True
        if "isolate" in args and view_diag_math.validate_isolate(args["isolate"], targets, checked):
            checked["isolate"] = True
        if "against" in args:
            checked["against"] = view_diag_math.validate_against(args["against"], checked)
    return checked


# RENDERED with other cameras that ``rendered_split`` cannot read one way: refused, saying what it can be.
RENDERED_CAMERA = ('RENDERED renders the scene\'s own camera: pass views ["SCENE_CAMERA"] alone, or choose LIT (the '
                   "scene's lights and world, any view), SOLID, WIREFRAME or MATERIAL")
# What a normalised request did, for the result the model reads (plan_validation, view_split).
RENDERED_SPLIT = ("RENDERED renders only the scene camera, so the host rendered SCENE_CAMERA and drew %s with LIT "
                  "(the scene's lights and world, any view): results lists both")
PICTURE_SHOWN = ("image shows an existing picture, which no camera or shading changes, so the host showed it as "
                 "RENDERED with views [\"SCENE_CAMERA\"]")


def _valid(calls):
    try:
        for call in calls:
            validate_view(TOOL_NAME, call)
    except ValueError:
        return False
    return True


def rendered_split(args):
    """``(calls, note)`` of RENDERED with ``SCENE_CAMERA`` and other named cameras (axes, FIT) and no other argument
    than targets and resolution: RENDERED for ``SCENE_CAMERA`` and LIT for the others, each call valid; else None.

    It has that one meaning, so the contract takes it (``validate_view``): a direct call runs both in one call
    (``view_split``); a Claude plan, whose views the request's budget counts call by call, gets them as two
    (``plan_validation``)."""
    views = args.get("views") if type(args) is dict else None
    if (type(views) is not list or any(type(view) is not str for view in views) or len(set(views)) != len(views)
            or args.get("shading") != RENDERED or set(args) - {"targets", "views", "shading", "resolution"}
            or not 1 < len(views) <= MAX_VIEWS or SCENE_CAMERA not in views
            or any(view not in FRAMINGS for view in views)):
        return None
    others = [view for view in views if view != SCENE_CAMERA]
    calls = [dict(args, views=[SCENE_CAMERA]), dict(args, views=others, shading=LIT)]
    return (calls, RENDERED_SPLIT % ", ".join(others)) if _valid(calls) else None


def normalize_view(args):
    """Rewrite unambiguous view refusals (RENDERED + extra named cameras -> RENDERED+LIT; ``image`` + 1 view ->
    RENDERED SCENE_CAMERA) and validate whole; returns ``(calls, note)`` or None if ambiguous."""
    if type(args) is not dict or type(args.get("views")) is not list:
        return None
    views = args["views"]
    if any(type(view) is not str for view in views) or len(set(views)) != len(views):
        return None
    if "image" in args:
        call = dict(args, shading=RENDERED, views=[SCENE_CAMERA])
        if args.get("shading", RENDERED) != RENDERED or len(views) != 1 or call == args or not _valid([call]):
            return None
        return [call], PICTURE_SHOWN
    return rendered_split(args)
