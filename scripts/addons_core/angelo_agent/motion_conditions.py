# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The conditions a motion job is made under that a later change can't be re-based onto (doc/angelo/ai_motion.rst,
"What a job refuses").

A job copies the rig into its own work scene when it starts and measures the motion there, in the scene's time. Some
changes the person makes while the model runs can be taken in (``job_motion_apply.refresh_copy`` makes the copy again
for a changed rig). These can't, because the motion is made for them and the work scene keeps them from the start:

* the scene's frame rate: the clip is timed and staged at the rate the job started with (an in-between's samples are
  fitted to the asked frames at that rate);
* Time Stretching: frames would play the animation at another time than the one the motion is measured at;
* the rig shown in its Rest Position: no key plays there, so nothing the job writes could be seen or checked.

``hold(runner)`` checks them all when the motion goes onto the copy (``refresh_copy``) and again at the hand-over
(``_check_ready``), and raises the same translated refusal admission gives (2.2.0 ai-motion v6 review r6 MUST 2, 3, 4).
"""

import bpy

from .ui_text import n_

REST_POSITION = n_("{name} is shown in its Rest Position, where no animation plays: set it to Pose Position "
                   "(Armature properties), then try again")
POSE_POSITION_ANIMATED = n_("{name}'s Pose Position is animated, so its poses could be read at rest: remove that "
                            "animation (Armature properties), then try again")
FRAME_RATE_CHANGED = n_("The scene's frame rate changed from {old} to {new} fps while the motion was made; nothing "
                        "changed on the character: run it again")


def fps(scene):
    render = scene.render
    return render.fps / render.fps_base


def _shown(value):
    return ("%.3f" % value).rstrip("0").rstrip(".")


def refuse_stretched_time(scene):
    """Refused while Time Stretching plays the scene's frames at another time (2.2.0 ai-motion v6 review r5 M8)."""
    from .job_motion import TIME_STRETCHED, refusal
    render = scene.render
    if render.frame_map_old != render.frame_map_new:
        raise refusal(TIME_STRETCHED, "UNSUPPORTED", old=render.frame_map_old, new=render.frame_map_new)


def refuse_rest_position(target, name):
    """Refused unless the rig is in Pose Position and nothing animates that (an armature's action, driver or NLA can
    switch it to Rest where a pose is read: r8 MUST 5). Checked at admission, wherever poses are read, at hand-over."""
    from .job_motion import refusal
    if target.data.pose_position != 'POSE':
        raise refusal(REST_POSITION, "VALIDATION", name=name)
    # The armature's own animation, and every object's that uses this armature (the rig's own ``data.`` channel, a
    # linked duplicate's: r12 MUST 3, r13 MUST 3).
    sharing = [o for o in bpy.data.objects if o.data == target.data]
    if _animated_pose_position(target.data) or any(_animated_pose_position(o) for o in sharing):
        raise refusal(POSE_POSITION_ANIMATED, "UNSUPPORTED", name=name)


def _animated_pose_position(data):
    ad = getattr(data, "animation_data", None)
    if ad is None:
        return False
    if any(_sets_pose_position(d.data_path) for d in getattr(ad, "drivers", ())):
        return True
    actions = [getattr(ad, "action", None), getattr(ad, "action_tweak_storage", None)]
    if getattr(ad, "use_nla", True) or getattr(ad, "use_tweak_mode", False):
        actions += [a for t in getattr(ad, "nla_tracks", ()) for a in _strip_actions(getattr(t, "strips", ()))]
    for action in actions:
        if action is None:
            continue
        layers = list(getattr(action, "layers", ()))
        if layers:
            for layer in layers:
                for strip in getattr(layer, "strips", ()):
                    for bag in getattr(strip, "channelbags", ()):
                        if any(_sets_pose_position(curve.data_path) for curve in bag.fcurves):
                            return True
        elif any(_sets_pose_position(curve.data_path) for curve in getattr(action, "fcurves", ())):
            return True
    return False


def _sets_pose_position(path):
    """Whether a path on the armature can set Pose Position, however it is spelled (``pose_position.`` resolves too:
    r11 MUST 4); any path naming it counts, a refusal at worst."""
    return "pose_position" in path


def _strip_actions(strips):
    """Every action NLA strips play, a meta strip's children included, however deep (r9 MUST 4)."""
    for strip in strips:
        if strip.action is not None:
            yield strip.action
        yield from _strip_actions(getattr(strip, "strips", ()))


def refusal_of(error):
    """{"refusal": {template, fields}} for a receipt when ``error`` was worded from a template, else {}."""
    template = getattr(error, "template", None)
    return {"refusal": {"template": template, "fields": dict(getattr(error, "fields", {}))}} if template else {}


def job_fps(runner):
    """The frame rate the job works at: the person's scene's when its work scene was made, kept as a value (a
    project-wide edit changes every scene, the work scene's too: r7 MUST 5)."""
    work = getattr(runner, "work", None)
    rate = getattr(work, "fps", None)
    return rate if rate is not None else fps(runner.scene)


NLA_SUPPRESSED = (   # i18n: refusal template for card display; locale catalogs frozen on this branch.
    "{name}'s NLA suppresses its active Action (soloed track or tweak mode): clear NLA solo or exit tweak mode, "
    "then try again"
)
NLA_TRACKS_PLAY = (   # i18n: refusal template for card display; locale catalogs frozen on this branch.
    "{name}'s NLA plays active strips with its Action: mute or disable NLA tracks on FK rigs (or remove NLA strips "
    "on control rigs), then try again"
)


def refuse_nla_playback(target, name, *, allow_tracks=()):
    """Refused when NLA suppresses or blends the rig's (or its armature data's) active Action: tweak mode or stale
    ``action_tweak_storage``, animated NLA, soloed track (even empty/muted), or unmuted NLA strips while ``use_nla``
    is on. Tracks listed in ``allow_tracks`` (e.g. Pose Connector's own clip track) are exempted."""
    from .job_motion import refusal
    from .motion_layers import nla_animated
    allowed = set(allow_tracks or ())
    owners = (target, getattr(target, "data", None))
    for owner in owners:
        ad = getattr(owner, "animation_data", None)
        if ad is None:
            continue
        if getattr(ad, "use_tweak_mode", False) or getattr(ad, "action_tweak_storage", None) is not None:
            raise refusal(NLA_SUPPRESSED, "VALIDATION", name=name)
        if nla_animated(ad):
            raise refusal(NLA_TRACKS_PLAY, "UNSUPPORTED", name=name)
        if not getattr(ad, "use_nla", True):
            continue
        tracks = getattr(ad, "nla_tracks", ())
        if any(getattr(t, "is_solo", False) for t in tracks):
            raise refusal(NLA_SUPPRESSED, "VALIDATION", name=name)
        if any(
            not getattr(t, "mute", False)
            and len(getattr(t, "strips", ()))
            and getattr(t, "name", "") not in allowed
            for t in tracks
        ):
            raise refusal(NLA_TRACKS_PLAY, "UNSUPPORTED", name=name)


def hold(runner):
    """Every condition above, on the job's own scene and rig, as admission refuses them."""
    from .job_motion import refusal
    scene = runner.scene
    refuse_stretched_time(scene)
    refuse_rest_position(runner.target, runner.target.name)
    allow_tracks = getattr(runner, "allow_nla_tracks", ())
    refuse_nla_playback(runner.target, runner.target.name, allow_tracks=allow_tracks)
    old, new = job_fps(runner), fps(scene)
    disturbed = getattr(getattr(runner, "work", None), "rate_disturbed", None)
    if disturbed is not None:   # Set on the work scene during a slice (r11 MUST 3), whatever the ratio (r12 MUST 2).
        raise refusal(FRAME_RATE_CHANGED, "STALE_REVISION", old=_shown(old), new="%d/%s" % (
            disturbed[0], _shown(disturbed[1])))
    pair = getattr(getattr(runner, "work", None), "rate", None)   # The live pair as the job started (r13 MUST 2):
    live = (scene.render.fps, scene.render.fps_base)              # 60/2 and 30/1 read differently to a driver.
    if abs(old - new) > 1e-6 or (pair is not None and live != pair):
        raise refusal(FRAME_RATE_CHANGED, "STALE_REVISION", old=_shown(old), new="%d/%s" % (live[0], _shown(live[1])))
