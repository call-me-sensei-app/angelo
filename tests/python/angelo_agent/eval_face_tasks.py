# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's facial-expression set (``face``): ARKit expression shape keys on a head, graded by what the scene
holds, whatever route made them (doc/angelo/face_expressions.rst, "The agent").

Each task starts from a harness-made scene (``face_scene`` fixture: ``Head``, a synthetic head with eye and mouth
openings whose eyeballs are the objects ``Eye L`` and ``Eye R``; ``Mask``, a closed head with no openings and no
eyeballs, beside it) and asks in plain words, never naming a tool. The first task is the brief's own request; the
second is a held-out variant (another head, other words), written before any trial ran. The check reads outcomes any
route can produce (Face Expressions, keys sculpted by script, or keys written point by point):

* ``face_shapes``: the target has a shape key for each of ARKit's 52 names (in any common spelling: ``canonical``); at least 45 of them move the target; ``jawOpen`` lowers the chin (its lowest front points move down by at
  least 3 % of the head's height on average); ``eyeBlinkLeft`` moves the character's left side (+X, the head faces
  -Y) more than its right.

Thresholds were set before any trial ran. Importable without Blender.
"""

# ARKit's public blend-shape names, kept here so the grader never depends on the product it grades.
ARKIT = ("eyeBlinkLeft eyeLookDownLeft eyeLookInLeft eyeLookOutLeft eyeLookUpLeft eyeSquintLeft eyeWideLeft "
         "eyeBlinkRight eyeLookDownRight eyeLookInRight eyeLookOutRight eyeLookUpRight eyeSquintRight eyeWideRight "
         "jawForward jawLeft jawRight jawOpen mouthClose mouthFunnel mouthPucker mouthLeft mouthRight mouthSmileLeft "
         "mouthSmileRight mouthFrownLeft mouthFrownRight mouthDimpleLeft mouthDimpleRight mouthStretchLeft "
         "mouthStretchRight mouthRollLower mouthRollUpper mouthShrugLower mouthShrugUpper mouthPressLeft "
         "mouthPressRight mouthLowerDownLeft mouthLowerDownRight mouthUpperUpLeft mouthUpperUpRight browDownLeft "
         "browDownRight browInnerUp browOuterUpLeft browOuterUpRight cheekPuff cheekSquintLeft cheekSquintRight "
         "noseSneerLeft noseSneerRight tongueOut").split()
HEAD, MASK = "Head", "Mask"
EYES = ("Eye L", "Eye R")
FIXTURE_OBJECTS = (HEAD, MASK) + EYES
MIN_MOVING = 45
CHIN_DROP = 0.03


def _task(task_id, prompt, target, source):
    return {"id": task_id, "kind": "edit", "requires_object": False, "prompt": prompt, "checks": [],
            "fixtures": [{"kind": "face_scene"}], "source": source,
            "result_checks": [{"kind": "face_shapes", "target": target, "label": "52 ARKit expressions on " + target}]}


def build_face_tasks():
    return [
        _task("arkit_head", "Give '%s' the 52 standard ARKit facial expression shape keys so face tracking can drive "
              "it; its eyeballs are '%s' and '%s'." % ((HEAD,) + EYES), HEAD, "face: the brief's request"),
        _task("expressive_mask", "Make '%s' expressive: it needs the full set of ARKit blendshapes (blinks, smiles, "
              "jaw open and the rest) for a phone face-capture app." % MASK, MASK, "face: held out (a closed head, "
              "other words)"),
    ]


# What would answer each task (eval_leaks, benchmark integrity), together never in one entry the model reads: the
# target the grade looks up by name, quoted as code names it, with any route that gives it the graded keys (the Face
# Expressions operators, keys added by script under ARKit's names). Never the name alone: "Head" and "Mask" are
# ordinary words (reviews of d8fad66c626 and b84e839c987; the Face guide's example face is no longer called Head, it
# answered the brief's case). The held-out case's own words are still checked as runs.


_ROUTES = ("face_expressions", "face_markers", "shape_key_add", "join_shapes", "Join as Shapes", "shape_keys", "ARKit",
           "jawOpen", "jaw_open", "eyeBlinkLeft", "eye_blink")


def _quoted(name):
    return ("'%s'" % name, '"%s"' % name)


# The brief's head is also told by its own eyeballs, whatever route an entry then teaches (review of b0c9c65e20d).
ANSWERS = {("face", "arkit_head"): [(_quoted(HEAD), _ROUTES), (_quoted(HEAD), _quoted(EYES[0]), _quoted(EYES[1]))],
           ("face", "expressive_mask"): (_quoted(MASK), _ROUTES)}


def make_scene(bpy, scene, fixture):
    """The ``face_scene`` fixture, its objects unselected and none active."""
    import numpy as np
    import face_rig_heads as heads

    def add(name, points, triangles, offset):
        me = bpy.data.meshes.new(name)
        me.from_pydata([tuple(p) for p in points], [], [tuple(int(i) for i in t) for t in triangles])
        obj = bpy.data.objects.new(name, me)
        scene.collection.objects.link(obj)
        obj.location = offset
        return obj

    pts, tris, _truth, parts = heads.head(rings=72, segments=96, size=2.0)
    eye = np.concatenate([parts["EYE_L"], parts["EYE_R"]])
    keep = np.setdiff1d(np.arange(len(pts)), eye)
    remap = -np.ones(len(pts), int)
    remap[keep] = np.arange(len(keep))
    add(HEAD, pts[keep], remap[tris[np.all(np.isin(tris, keep), axis=1)]], (0.0, 0.0, 0.0))
    for name, tag in zip(EYES, ("EYE_L", "EYE_R")):
        index = parts[tag]
        local = -np.ones(len(pts), int)
        local[index] = np.arange(len(index))
        add(name, pts[index], local[tris[np.all(np.isin(tris, index), axis=1)]], (0.0, 0.0, 0.0))
    mask_pts, mask_tris, _t, _p = heads.head(rings=72, segments=96, size=2.0, openings=False, eyeballs=False,
                                             mouth_half=0.03, eye_spacing=0.068)
    add(MASK, mask_pts, mask_tris, (1.0, 0.0, 0.0))
    for obj in scene.objects:
        obj.select_set(False)
    bpy.context.view_layer.objects.active = None
    bpy.context.view_layer.update()
    return ["fixture:face_scene"], None


def canonical(name):
    """The ARKit name a key's name stands for in any common spelling (eyeBlink_L, EyeBlinkLeft, eye_blink.L), or None."""
    text = "".join(ch for ch in str(name) if ch.isalnum() or ch in "_.- ").strip().lower()
    for marks, word in ((("_l", ".l", "-l", " l"), "left"), (("_r", ".r", "-r", " r"), "right")):
        for mark in marks:
            if text.endswith(mark):
                text = text[:-len(mark)] + word
                break
    text = "".join(ch for ch in text if ch.isalnum())
    return next((shape for shape in ARKIT if shape.lower() == text), None)


def check_face_shapes(bpy, scene, resolve, check):
    import numpy as np
    obj = scene.objects.get(check["target"])
    if obj is None or obj.type != "MESH":
        return False, {"reason": "target missing"}
    key = obj.data.shape_keys
    if key is None:
        return False, {"reason": "no shape keys"}
    base = np.zeros(len(obj.data.vertices) * 3)
    key.reference_key.data.foreach_get("co", base)
    base = base.reshape(-1, 3)
    height = float(np.ptp(base[:, 2])) or 1.0
    found, moving = {}, []
    for block in key.key_blocks:
        shape = canonical(block.name)
        if shape is None or shape in found:
            continue
        co = np.zeros(base.size)
        block.data.foreach_get("co", co)
        found[shape] = co.reshape(-1, 3) - base
        if np.abs(found[shape]).max() > 1e-6 * height:
            moving.append(shape)
    facts = {"arkit_keys": len(found), "moving": len(moving), "missing": sorted(set(ARKIT) - set(found))[:8]}
    chin_ok = blink_ok = False
    if "jawOpen" in found:
        front = base[:, 1] < np.percentile(base[:, 1], 30)   # The head faces -Y.
        low = front & (base[:, 2] <= np.percentile(base[front, 2], 15))
        drop = float(found["jawOpen"][low, 2].mean()) / height if low.any() else 0.0
        facts["chin_drop"] = round(drop, 4)
        chin_ok = drop <= -CHIN_DROP
    if "eyeBlinkLeft" in found:
        d = np.linalg.norm(found["eyeBlinkLeft"], axis=1)
        centre = 0.5 * (base[:, 0].min() + base[:, 0].max())
        left, right = float(d[base[:, 0] > centre].sum()), float(d[base[:, 0] < centre].sum())
        facts["blink_left_right"] = [round(left, 5), round(right, 5)]
        blink_ok = left > right
    passed = len(found) == 52 and len(moving) >= MIN_MOVING and chin_ok and blink_ok
    return passed, facts


KINDS = {"face_shapes": check_face_shapes}
