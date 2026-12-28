# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Effective render-layer sampling for production jobs and bounded looks.

Cycles USE replaces the scene count, BOUNDED takes the smaller nonzero count,
and IGNORE uses the scene count. EEVEE has no policy: a nonzero layer count
replaces the scene's, as USE does (``eevee_sampling.cc``). Zero layer samples
always inherit the scene. The look preserves lower layer counts and the
person's IGNORE policy, caps every rendered layer, and enables both denoising
switches. Returned setting paths use the existing scene restore tag, including
recovery after file load.

``settings`` writes the sampling policy and every rendered layer's count, even
those it leaves unchanged, so the job holds them all: animation of any of them
is muted for the job (``job_animated_settings``), and what renders on every
frame is what admission measured. ``reader`` gives admission the greatest value
an animated setting takes on the job's frames when the job does not set it.
"""

import os

from . import job_animated_settings as animated
from .job_settings import get, scene_value

SAMPLES = {"CYCLES": "cycles.samples", "BLENDER_EEVEE": "eevee.taa_render_samples",
           "BLENDER_EEVEE_NEXT": "eevee.taa_render_samples"}
POLICY = "cycles.use_layer_samples"
CPU_DRAFT_ENV = "ANGELO_CPU_DRAFT"
CPU_DRAFT_THRESHOLD = 0.05
CPU_DRAFT_MIN_SAMPLES = 8
CPU_FAST_GI_ENV = "ANGELO_CPU_FAST_GI"
CPU_FAST_GI_BOUNCES = (("max_bounces", 4), ("diffuse_bounces", 2), ("glossy_bounces", 2))
_FAST_GI_KEYS = frozenset({"cycles.use_fast_gi", "cycles.fast_gi_method", "cycles.ao_bounces_render",
                           *(f"cycles.{prop}" for prop, _ in CPU_FAST_GI_BOUNCES)})
_DRAFT_KEYS = frozenset({"cycles.use_adaptive_sampling", "cycles.adaptive_threshold",
                         "cycles.adaptive_min_samples", "cycles.denoising_prefilter"})


def _env_truthy(name, default):
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"", "0", "false", "no", "off"}


def _cycles_device_state(scene):
    """Authoritative Cycles execution backend: ``'gpu'``, ``'cpu'``, or ``'unknown'``.

    Consults ``render_device.shown(scene)`` first so ``--cycles-device`` overrides win over
    ``scene.cycles.device`` and an unresolved startup ``'listing'`` state is never misclassified
    as CPU. Falls back to ``scene.cycles.device`` when Cycles preferences are unavailable.
    """
    if getattr(getattr(scene, "render", None), "engine", None) != "CYCLES":
        return "unknown"
    try:
        from . import render_device
        shown = render_device.shown(scene)
        if isinstance(shown, dict) and "gpu" in shown:
            if shown["gpu"]:
                return "gpu"
            if shown.get("reason") == "listing":
                return "unknown"
            return "cpu"
    except Exception:
        pass
    cycles = getattr(scene, "cycles", None)
    dev = getattr(cycles, "device", "CPU")
    if dev == "GPU":
        return "gpu"
    if dev == "CPU":
        return "cpu"
    return "unknown"


def cycles_is_cpu(scene):
    """Whether a Cycles render of ``scene`` is confirmed to execute on CPU."""
    return _cycles_device_state(scene) == "cpu"


def cycles_is_gpu(scene):
    """Whether a Cycles render of ``scene`` is confirmed to execute on GPU."""
    return _cycles_device_state(scene) == "gpu"


def cpu_look_settings(scene):
    """Temporary Cycles settings for opt-in CPU draft / Fast GI RENDERED looks (restored by ``LookSettings``).

    Default CPU looks keep exact F12 sampling and GI parity (no adaptive-sampling no-op, no GI
    bias). Explicit opt-ins:
    - ``ANGELO_CPU_DRAFT=1``: active adaptive early termination (``adaptive_min_samples <= 8``,
      ``adaptive_threshold >= 0.05``) and ``FAST`` denoiser prefilter.
    - ``ANGELO_CPU_FAST_GI=1``: 1-bounce REPLACE Fast GI + capped diffuse/glossy/max bounces.
    """
    if not cycles_is_cpu(scene):
        return {}
    cycles = getattr(scene, "cycles", None)
    if cycles is None:
        return {}
    values = {}
    if _env_truthy(CPU_DRAFT_ENV, False):
        if hasattr(cycles, "use_adaptive_sampling"):
            values["cycles.use_adaptive_sampling"] = True
        if hasattr(cycles, "adaptive_threshold"):
            cur_thresh = float(getattr(cycles, "adaptive_threshold", 0.01))
            values["cycles.adaptive_threshold"] = max(cur_thresh, CPU_DRAFT_THRESHOLD)
        if hasattr(cycles, "adaptive_min_samples"):
            cur_min = int(getattr(cycles, "adaptive_min_samples", 0))
            values["cycles.adaptive_min_samples"] = min(cur_min, CPU_DRAFT_MIN_SAMPLES) if cur_min > 0 else CPU_DRAFT_MIN_SAMPLES
        if hasattr(cycles, "denoising_prefilter"):
            values["cycles.denoising_prefilter"] = "FAST"
    if _env_truthy(CPU_FAST_GI_ENV, False) and hasattr(cycles, "use_fast_gi"):
        values["cycles.use_fast_gi"] = True
        if hasattr(cycles, "fast_gi_method"):
            values["cycles.fast_gi_method"] = "REPLACE"
        if hasattr(cycles, "ao_bounces_render"):
            raw_ao = getattr(cycles, "ao_bounces_render", None)
            cur_ao = 1 if raw_ao is None else int(raw_ao)
            values["cycles.ao_bounces_render"] = min(cur_ao, 1)
        for prop, limit in CPU_FAST_GI_BOUNCES:
            if hasattr(cycles, prop):
                values["cycles." + prop] = min(int(getattr(cycles, prop)), limit)
    return values


def aether_look_settings(scene, *, quality="FAST", purpose="VIEW", preserve_samples=False, environ=None):
    """Temporary Cycles neural preview settings for VIEW / HYDRA / DIFF_LOOKDEV looks ONLY.

    Never applies to RENDER_STILL / F12 deliverables (raises ValueError on forbidden purposes).
    Returns ``{}`` when ``ANGELO_MARS_AETHER_PREVIEW=0`` or scene engine is not ``CYCLES``.
    """
    from . import perf_flags
    if not perf_flags.mars_aether_preview(environ):
        return {}
    if getattr(getattr(scene, "render", None), "engine", None) != "CYCLES":
        return {}
    cycles = getattr(scene, "cycles", None)
    if cycles is None:
        return {}
    from . import mars_aether_preview
    cfg = mars_aether_preview.select_aether_preview_config(
        scene, quality=quality, purpose=purpose, environ=environ,
    )
    if not cfg.get("enabled"):
        return {}
    return {
        "cycles." + k: v
        for k, v in (cfg.get("settings") or {}).items()
        if hasattr(cycles, k) and not (preserve_samples and k == "samples")
    }


def cpu_look_mutations(scene, values):
    """Return ``(fast_gi_changed, draft_changed)`` comparing planned look ``values`` against ``scene``."""
    cycles = getattr(scene, "cycles", None)
    if cycles is None:
        return False, False
    fast_gi = any(
        key in values and getattr(cycles, key.split(".", 1)[1], None) != values[key]
        for key in _FAST_GI_KEYS
    )
    draft = any(
        key in values and getattr(cycles, key.split(".", 1)[1], None) != values[key]
        for key in _DRAFT_KEYS
    )
    return fast_gi, draft


def layers(window):
    scene = window.scene
    if getattr(scene.render, "use_single_layer", False):
        return [window.view_layer]
    return [layer for layer in scene.view_layers if layer.use]


def _mode(scene, read):
    """The layer-sample policy of the scene's engine: Cycles' own, USE for EEVEE, else IGNORE."""
    engine = read("render.engine")
    if engine == "CYCLES":
        return read(POLICY) if hasattr(scene.cycles, "use_layer_samples") else "IGNORE"
    return "USE" if engine in SAMPLES else "IGNORE"


def reader(window, frames=None):
    """``read(path)``: the person's own value, or with ``frames`` its greatest value on them when animated.

    Raises ``job_animated_settings.AnimationUnbounded`` when an animated value
    cannot be known in advance, and for an animated sampling policy, whose
    enumeration has no greatest value.
    """
    scene = window.scene

    def read(path):
        value = scene_value(scene, path)
        if frames is None or isinstance(value, str):
            if frames is not None and animated.channels(scene, (path,)):
                raise animated.AnimationUnbounded(
                    "The scene's %s is animated, so a job cannot know it on every frame before rendering. Give "
                    "samples in the request; the job then holds the sampling for every frame" % path,
                    code="UNSUPPORTED")
            return value
        return animated.bound(scene, path, value, frames)
    return read


def counts(window, scene_count, *, requested=None, preserve_inherited=False, read=None):
    """``[(layer, effective samples)]`` for the actual UI render selection.

    Explicit production samples replace the scene count and cap nonzero layer
    overrides. A look additionally preserves a lower original inherited count.
    Original values come from the restore tag when another job is running;
    ``read`` (``reader``) bounds the values the job will not hold.
    """
    scene = window.scene
    read = read or reader(window)
    count = scene_count if requested is None else requested
    mode = _mode(scene, read)
    result = []
    for layer in layers(window):
        effective = count
        if mode != "IGNORE":
            own = read(layer.path_from_id() + ".samples")
            effective = own or (scene_count if preserve_inherited else count)
            if mode == "BOUNDED" or requested is not None:
                effective = min(effective, count)
        result.append((layer, effective))
    return result


def scene_samples(window):
    """Greatest effective layer count of the scene's engine before a look changes settings."""
    path = SAMPLES.get(scene_value(window.scene, "render.engine"))
    if path is None:
        return None
    count = scene_value(window.scene, path)
    return max((value for _layer, value in counts(window, count)), default=count)


def settings(window, cap, *, look=False):
    """Temporary layer settings beside an explicit scene sample count ``cap``.

    Denoising belongs to the look policy only; production retains the artist's
    switches. RNA owns name escaping through each layer's path_from_id(). Every
    rendered layer's count and the Cycles policy are written so the job holds
    them; EEVEE, which has no Bounded policy, gets each nonzero count capped.
    """
    scene = window.scene
    values = {}
    if look and scene.render.engine == "CYCLES":
        values["cycles.use_denoising"] = True
        if cycles_is_gpu(scene) and hasattr(scene.cycles, "denoising_use_gpu"):
            values["cycles.denoising_use_gpu"] = True
        values.update(cpu_look_settings(scene))
    mode = _mode(scene, lambda path: get(scene, path))
    if scene.render.engine == "CYCLES" and hasattr(scene.cycles, "use_layer_samples"):
        values[POLICY] = "BOUNDED" if mode == "USE" else mode
    inherited = get(scene, SAMPLES[scene.render.engine]) if scene.render.engine in SAMPLES else cap
    for layer in layers(window):
        if mode != "IGNORE":  # Ignored layer counts render nothing; the others are held, capped where needed.
            own = layer.samples
            # Raising the scene count to the cap must not raise a layer that inherits a lower count with it.
            if look and mode == "USE" and not own and inherited < cap:
                own = inherited
            elif scene.render.engine != "CYCLES" and own:
                own = min(own, cap)
            values[layer.path_from_id() + ".samples"] = own
        if look and scene.render.engine == "CYCLES" and hasattr(layer, "cycles"):
            values[layer.path_from_id() + ".cycles.use_denoising"] = True
    return values
