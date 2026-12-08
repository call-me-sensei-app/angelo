# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keys written in a stage play at the frames they were written for only while the destination scene maps time one to
one (Time Stretching's old and new frame maps equal). A kernel that keys checks that while staging (``require``),
and commit checks it again on the scene it writes into, just before any write (``check``), so a map changed while a
preview waited never installs keys that play at other frames.

Likewise a kernel whose result was measured on evaluated geometry that the scene's frame rate (anything driven by
seconds) and Simplify settings shape
(Subdivision and Multires levels, child particles that instance colliders, and every other ``simplify_`` setting)
records the settings it measured under (``require_evaluation``): staging copies the destination's frame rate before
its first evaluation (``program_objects``) and checks both the frame rate and effective Simplify settings for
equivalence with the destination's before recording them, and commit checks them again. A Simplify setting animated
or driven in the destination is refused: one record cannot stand for every frame (no bpy import)."""

from .program_jobs import ProgramError
from .refusal_codes import RefusalError

KEYED = "keys_need_time_map"   # stage extras flag: a kernel wrote keys for the destination's frames
EVALUATED = "evaluation_settings"   # stage extras: the frame rate and Simplify settings a kernel measured under
PREFIX = "simplify_"   # every Simplify setting of RenderSettings (Blender's whole Simplify panel)


def _simplify_names(render):
    """The identifiers of ``render``'s Simplify settings, as its RNA lists them."""
    rna = getattr(render, "bl_rna", None)
    names = [p.identifier for p in rna.properties] if rna is not None else list(vars(render))
    return sorted(name for name in names if name.startswith(PREFIX))


def _plain(value):
    return tuple(value) if hasattr(value, "__len__") and not isinstance(value, str) else value


TIME = ("fps", "fps_base")   # the frame rate: what a frame is in seconds (Scene Time's Seconds, simulations); the
# stage takes the person's before its first evaluation (program_objects), recorded here and checked at commit


def evaluation_settings(scene):
    """The scene's settings that shape what evaluated geometry shows at a frame, as they take effect: the frame rate,
    and the Simplify settings (each counts only while Simplify is on)."""
    render = scene.render
    on = bool(render.use_simplify)
    out = {"use_simplify": on}
    out.update({name: getattr(render, name, None) for name in TIME})
    for name in _simplify_names(render):
        out[name] = _plain(getattr(render, name)) if on else None
    return out


def animated_settings(scene):
    """Data paths of the scene's Simplify settings that an F-Curve (any layer of its Action, any NLA strip, meta
    strips' children included) or a driver animates."""
    animation = getattr(scene, "animation_data", None)
    if animation is None:
        return []
    curves = list(getattr(animation, "drivers", ()))
    actions = [(animation.action, animation.action_slot)] if getattr(animation, "action", None) else []
    strips = [strip for track in getattr(animation, "nla_tracks", ()) for strip in track.strips]
    while strips:   # meta strips' children too: Blender evaluates them all
        strip = strips.pop()
        if getattr(strip, "action", None) is not None:
            actions.append((strip.action, getattr(strip, "action_slot", None)))
        strips.extend(getattr(strip, "strips", ()))
    for action, slot in actions:
        for layer in getattr(action, "layers", ()):
            for strip in layer.strips:
                bag = strip.channelbag(slot) if slot is not None else None
                curves += list(bag.fcurves) if bag is not None else []
    return sorted({c.data_path for c in curves
                   if c.data_path in ("render.use_simplify",) or c.data_path.startswith("render." + PREFIX)})


def require_evaluation(extras, stage_scene, live_scene):
    """Refuse staging when the stage would show geometry differently from ``live_scene`` (the reason named), or when
    ``live_scene`` animates a Simplify setting; else record the settings for commit."""
    animated = animated_settings(live_scene)
    if animated:
        raise RefusalError("The scene animates its Simplify settings (%s), so a staged measurement cannot stand for "
                           "every frame; remove that animation or run it from its card" % ", ".join(animated[:4]),
                           code="UNSUPPORTED")
    live, staged = evaluation_settings(live_scene), evaluation_settings(stage_scene)
    if live != staged:
        changed = sorted(key for key in live if live[key] != staged.get(key))
        raise RefusalError("The scene's frame rate or Simplify settings (%s) change how meshes are shown, and a staged "
                           "measurement would not see them; run it from its card"
                           % ", ".join("%s=%s" % (key, live[key]) for key in changed[:4]), code="UNSUPPORTED")
    extras[EVALUATED] = live


def require(extras):
    """Record that the staged program wrote keys or measured animated geometry at the destination's frames
    (``ActionContext.extras``): both hold only while it maps time one to one."""
    extras[KEYED] = True


def check(scene, extras, stage_scene=None):
    """Refuse the commit when the staged program wrote keys or measured at the destination's frames and ``scene``
    stretches time now, or measured geometry under a frame rate or Simplify settings that ``scene`` no longer has or
    that the program itself changed on its stage (the settings commit would bring along with the pose)."""
    measured = extras.get(EVALUATED)
    if measured is not None and (scene is None or evaluation_settings(scene) != measured or animated_settings(scene)
                                 or (stage_scene is not None and evaluation_settings(stage_scene) != measured)):
        raise ProgramError("The scene's frame rate or Simplify settings changed after the program was staged, so what "
                           "it measured is not what the scene shows. The staged program was discarded, not applied",
                           code="STALE_SETTING")
    if not extras.get(KEYED):
        return
    if scene is None:
        raise ProgramError("The staged program has no scene to check its frames in; it was discarded, not applied",
                           code="STALE_SETTING")
    render = scene.render
    if render.frame_map_old != render.frame_map_new:
        raise ProgramError("The scene's Time Stretching changed (frame map %d to %d) after the program was staged; "
                           "its keys would play, and what it measured would stand, at other frames. The staged "
                           "program was discarded, not applied"
                           % (render.frame_map_old, render.frame_map_new), code="STALE_SETTING")
