# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""fal's 3D models on the fal connection, each to a GLB: Microsoft TRELLIS 2 and Tencent Hunyuan 3D v3.6. No Blender
dependency.

The fal connection serves video (``fal_models``) and 3D (here): its registry entry lists both, each model with its
own kind (``provider_registry.model_kind``), so these show in Media Studio's 3D tab beside Tripo and Meshy and go
wherever a 3D model can (``angelo_studio_generate``, Flows' Generate 3D steps, a dropped photo's Make a 3D model).
A job uses the video jobs' queue path (``fal_video.submit_and_follow``: uploads, ONE submit, the returned links, Stop,
pause and resume) and saves the result as ``model.glb`` (``save_model``) like Tripo's and Meshy's.

``MODELS`` is the only place the models differ. Each row is read from ``https://fal.ai/models/<endpoint>/llms.txt``
and fal's queue OpenAPI document of each endpoint (``tests/python/angelo_agent/fixtures/fal_video_schemas.json``):

* ``fal-ai/trellis-2`` (2026-10-30) takes one ``image_url``, ``fal-ai/trellis-2/multi`` several ``image_urls``
  ("multiple views of the same object"); both answer ``model_glb``. Studio's target polygon count maps to
  ``decimation_target`` (5,000 to 2,000,000); TRELLIS always textures its model, so "Textures off" is refused rather
  than ignored. Other settings keep fal's defaults (``resolution`` 1024).
* ``hunyuan-3d/v3.6/text-to-3d`` takes a ``prompt`` (at most 1,024 characters) and ``hunyuan-3d/v3.6/image-to-3d``
  one front-view ``image_url`` (2026-12-01); both answer ``model_glb``. The target polygon count maps to
  ``face_count`` (1,000 to 2,000,000). Studio's "Textures & PBR" maps to ``generate_type`` Normal with
  ``enable_pbr`` on, or Geometry (an untextured model) when off. ``face_count`` is a target: with ``face_strict_mode``
  off (fal's default, which Angelo keeps) "the model adjusts the face count to the geometric error", so a model may
  come back with more (a live text-to-3D asked for 20,000 returned 93,857; an image-to-3D returned exactly 20,000),
  and the control says so (``controls``: ``may_exceed`` True; Studio's note, ``studio_3d_price.count_note``). The image endpoint's extra ``view_images`` must each
  name their camera view (back, left, ...), which Studio's references don't say, so one image is taken and more are
  refused rather than guessed. With an image the prompt is not sent: the endpoint takes none. Texture size, format,
  style and the other settings keep fal's defaults (4K textures).
"""

from .ui_text import n_

MODELS = {
    "trellis-2": {"name": "TRELLIS 2", "app": "fal-ai/trellis-2", "image": "fal-ai/trellis-2",
                  "multi": "fal-ai/trellis-2/multi", "text": None, "polycount": (5000, 2000000), "untextured": False,
                  "images": 4, "output_field": "model_glb"},
    "hunyuan-3d-3.6": {"name": "Hunyuan 3D v3.6", "app": "hunyuan-3d/v3.6", "image": "hunyuan-3d/v3.6/image-to-3d",
                       "multi": None, "text": "hunyuan-3d/v3.6/text-to-3d", "polycount": (1000, 2000000),
                       "untextured": True, "images": 1, "prompt_max": 1024, "polycount_target": True,
                       "output_field": "model_glb"},
    "tripo-p2": {"name": "Tripo P2", "app": "tripo3d/p2", "image": "tripo3d/p2/image-to-3d", "multi": None,
                 "text": "tripo3d/p2/text-to-3d", "polycount": (48, 50000), "untextured": True, "images": 1,
                 "prompt_max": 1024, "output_field": "model_mesh"},
    "tripo-h3.1": {"name": "Tripo H3.1", "app": "tripo3d/h3.1", "image": "tripo3d/h3.1/image-to-3d",
                   "multi": "tripo3d/h3.1/multiview-to-3d", "text": "tripo3d/h3.1/text-to-3d",
                   "polycount": (1000, 2000000), "untextured": True, "images": 4, "prompt_max": 1024,
                   "output_field": "model_mesh"},
    "meshy-7.1": {"name": "Meshy 7.1", "app": "meshy/v7.1", "image": "meshy/v7.1/image-to-3d",
                  "multi": "meshy/v7.1/multi-image-to-3d", "text": "meshy/v7.1/text-to-3d",
                  "polycount": (100, 300000), "untextured": True, "images": 4, "prompt_max": 600,
                  "output_field": "model_glb"},
    "meshy-t2.5": {"name": "Meshy T2.5", "app": "meshy/t2.5", "image": "meshy/t2.5/image-to-3d", "multi": None,
                   "text": "meshy/t2.5/text-to-3d", "polycount": (100, 30000), "untextured": True, "images": 1,
                   "prompt_max": 600, "output_field": "model_glb"},
}
APPS = frozenset(spec["app"] for spec in MODELS.values())
ENDPOINTS = frozenset(spec[key] for spec in MODELS.values() for key in ("image", "multi", "text") if spec[key])
MAX_IMAGES = max(spec["images"] for spec in MODELS.values())   # Studio's reference limit is four.


def _refusal(template, **fields):
    from .studio_state import StudioValueError
    from .refusal_codes import coded
    return coded(StudioValueError(template, **fields), "VALIDATION")   # A model's option refused: nothing ran.


def _spec(model):
    if model not in MODELS:
        raise _refusal(n_("Choose a supported 3D model"))
    return MODELS[model]


def app_of(endpoint):
    """The (owner/app) whose request URLs fal returns for ``endpoint`` (an admitted endpoint id only)."""
    return next(spec["app"] for spec in MODELS.values() if endpoint in (spec["image"], spec["multi"], spec["text"]))


def takes_text(model):
    """Whether ``model`` makes a model from a prompt alone (no reference image)."""
    return bool(_spec(model)["text"])


def controls(model):
    """The agent catalog's controls for a fal 3D model (``studio_agent.capabilities``)."""
    spec = _spec(model)
    minimum, maximum = spec["polycount"]
    polycount = {"minimum": minimum, "maximum": maximum}
    if spec.get("polycount_target"):   # A target the model may exceed (fal documents it so; the live run did).
        polycount["may_exceed"] = True   # A flag, not prose: the activity details show results as they are.
    return {"polycount": polycount,
            "texture": [False, True] if spec["untextured"] else [True],
            "references_min": 0 if spec["text"] else 1, "references_max": spec["images"]}


def checked_options(model, options):
    spec = _spec(model)
    minimum, maximum = spec["polycount"]
    try:
        polycount = int(options.get("polycount", 10000))
    except (TypeError, ValueError):
        raise _refusal(n_("Enter a whole-number target polygon count")) from None
    if not minimum <= polycount <= maximum:
        raise _refusal(n_("Target polygon count must be between {minimum} and {maximum}"),
                       minimum=f"{minimum:,}", maximum=f"{maximum:,}")
    texture = options.get("texture", True) is not False
    if not texture and not spec["untextured"]:
        raise _refusal(n_("TRELLIS always makes a textured model; turn Textures on"))
    return {"polycount": polycount, "texture": texture}


def _hunyuan_body(chosen):
    body = {"face_count": chosen["polycount"], "generate_type": "Normal" if chosen["texture"] else "Geometry"}
    if chosen["texture"]:
        body["enable_pbr"] = True   # Studio's switch is "Textures & PBR", as Tripo's and Meshy's.
    return body


def _tripo_body(chosen):
    # Tripo docs: enabling pbr also enables textures, so both must be false when untextured.
    return {"face_limit": chosen["polycount"], "texture": chosen["texture"], "pbr": chosen["texture"]}


def _meshy_body(model, chosen, is_text):
    body = {"target_polycount": chosen["polycount"], "enable_pbr": chosen["texture"]}
    if model == "meshy-7.1":
        body.update(topology="triangle", should_remesh=True)
    if is_text:
        body["mode"] = "full" if chosen["texture"] else "preview"
    else:
        body["should_texture"] = chosen["texture"]
    return body


def _body(model, chosen, is_text):
    if model == "trellis-2":
        return {"decimation_target": chosen["polycount"]}
    if model == "hunyuan-3d-3.6":
        return _hunyuan_body(chosen)
    if model in {"tripo-p2", "tripo-h3.1"}:
        return _tripo_body(chosen)
    return _meshy_body(model, chosen, is_text)


def request(model, options, images, prompt=""):
    """The endpoint id and body for ``images`` (already-uploaded HTTPS URLs) or, with none, ``prompt``."""
    spec = _spec(model)
    chosen = checked_options(model, options)
    if len(images) > spec["images"]:
        if spec["images"] == 1:
            raise _refusal(n_("Use one reference image with this model"))
        raise _refusal(n_("Use at most {count} reference images with this model"), count=spec["images"])
    if not images:
        if not spec["text"]:
            raise _refusal(n_("TRELLIS makes a model from an image; add a reference image"))
        text = (prompt or "").strip()
        if not text:
            raise _refusal(n_("Describe what you want to generate"))
        if len(text) > spec["prompt_max"]:
            raise _refusal(n_("Keep the prompt under {count} characters for this model"), count=f"{spec['prompt_max']:,}")
        return spec["text"], dict(_body(model, chosen, True), prompt=text)
    body = _body(model, chosen, False)
    if len(images) == 1:
        return spec["image"], dict(body, image_url=images[0])
    return spec["multi"], dict(body, image_urls=list(images))


def sends_prompt(model, references):
    """Whether a generation of ``model`` with ``references`` sends the prompt (an image endpoint takes none)."""
    return not references and takes_text(model)


def validate(model, options, references, prompt=""):
    """Every refusal ``generate`` could make before uploading or billing anything."""
    return request(model, options, ["https://fal.media/angelo-placeholder.png"] * len(references), prompt)
