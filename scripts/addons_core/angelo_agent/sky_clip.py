# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The render camera's clip end while Sky and Sun's haze is on (doc/angelo/sky_atmosphere.rst, "What the sky keeps";
split from sky_system by the 500-line rule). Fog stretches the camera past the haze; each scene's sky keeps how far it
needs its camera to reach (``clip_need``, the camera in ``sky_system.CAMERA_REF``), and a camera is stretched only when
some scene's sky needs it to reach farther than it does, its own value then kept on it (``CLIP_BASE``, and the value
the sky gave it, ``CLIP_SET``): it reaches the farthest any scene still needs, whichever goes first, and gets its own
value back when none does. A change by hand while a sky is on becomes the camera's own."""

import bpy
from mathutils import Vector

# On a camera a sky stretched: its own clip end, and the value the sky last gave it (a change since is the person's).
CLIP_BASE, CLIP_SET = "_angelo_sky_clip_base", "_angelo_sky_clip_set"


def _needs(camera, scene=None, need=None):
    """How far each scene's sky needs ``camera`` to reach (its ``clip_need``); ``scene``'s own is ``need``."""
    values = [need] if need is not None else []
    for other in bpy.data.scenes:
        if other != scene and sky_system.ref(other, sky_system.CAMERA_REF) == camera:
            value = sky_system.state(other).get("clip_need")
            if isinstance(value, (int, float)):
                values.append(float(value))
    return values


def _settle_clip(camera, scene=None, need=None, needs=None):
    """``camera``'s clip end: past the farthest haze any scene's sky needs, else its own value back (``CLIP_BASE``)
    and the memory dropped. Tagged (its own value kept) only once a sky needs it to reach farther than it does; any
    change by hand since the sky set it (compared with the value Blender stored) becomes the camera's own."""
    if camera is None:
        return
    needs = _needs(camera, scene, need) if needs is None else needs
    if CLIP_BASE not in camera:
        if not needs or max(needs) <= camera.clip_end:
            return
        camera[CLIP_BASE] = camera[CLIP_SET] = camera.clip_end
    base, given = float(camera[CLIP_BASE]), float(camera.get(CLIP_SET, camera.clip_end))
    if camera.clip_end != given:
        base = camera.clip_end
    camera.clip_end = max([base] + needs)
    if needs:
        camera[CLIP_BASE], camera[CLIP_SET] = base, camera.clip_end
    else:
        for key in (CLIP_BASE, CLIP_SET):
            if key in camera:
                del camera[key]


def settle_clips():
    """Every camera a sky stretched or a scene's sky needs, against the scenes that still need it (a scene deleted
    with its sky on; a camera shortened by hand): run before a save and after a load or an Undo."""
    needs = {}   # One pass over the scenes: each camera's needs (a file with many shots stays linear).
    for each in bpy.data.scenes:
        camera, need = sky_system.ref(each, sky_system.CAMERA_REF), sky_system.state(each).get("clip_need")
        if camera is not None:
            needs.setdefault(camera, [])
            if isinstance(need, (int, float)):
                needs[camera].append(float(need))
    for camera in bpy.data.cameras:
        if CLIP_BASE in camera:
            needs.setdefault(camera, [])
    for camera, values in needs.items():
        _settle_clip(camera, needs=values)


def _far(scene, haze):
    """(the render camera's data, how far it must reach past ``haze``'s farthest corner), or None."""
    camera = scene.camera
    if camera is None or camera.type != "CAMERA" or haze is None or haze.type != "MESH" or not haze.data.vertices:
        return None   # No camera, or a haze emptied since: nothing to reach.
    eye = camera.matrix_world.translation
    origin = Vector(haze.location)   # Made by data with no rotation or scale; its matrix may not be evaluated yet.
    return camera.data, max((origin + vertex.co - eye).length for vertex in haze.data.vertices) * sky_system.CLIP_MARGIN


def _reach_haze(scene, haze, kept):
    """The render camera reaches past the haze box's farthest corner (``sky_system.CLIP_MARGIN``): this scene's need is kept
    (``clip_need``, the camera in ``sky_system.CAMERA_REF``) and the camera settled against every scene's."""
    found = _far(scene, haze)
    if found is None:
        return
    data, far = found
    sky_system._point(scene, sky_system.CAMERA_REF, data)
    kept["clip_need"] = far
    _settle_clip(data, scene, far)


def _restore_clip(scene, kept):
    """This scene's sky no longer needs its camera to reach: the camera settles against the other scenes' needs."""
    camera = sky_system.ref(scene, sky_system.CAMERA_REF)
    kept.pop("clip_need", None)
    sky_system._point(scene, sky_system.CAMERA_REF, None)
    _settle_clip(camera, scene, None)


# Last: sky_system imports this module's names back, so every one of them exists before it runs (either module may be
# imported first).
from . import sky_system  # noqa: E402
