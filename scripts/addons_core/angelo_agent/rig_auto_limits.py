# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native, editable limits for a freshly generated Rig from Markers human.

Rigify blends IK and FK on the original (ORG) bones. A limit there sees the combined turn,
including finger master and detail rotations. Control-space limits on an IK target instead
would measure the hand from the world, not the forearm. Spine controls distribute their own
turns, so limit them directly. Root and torso placement stay free. No Python at playback.
"""

import math

from . import rig_auto_fingers

SWITCH = "angelo_joint_limits"
FOLLOW = "angelo_tip_follow"
NAME = "Angelo Joint Limit"
LIMB = ("upper_arm", "forearm", "hand", "thigh", "shin", "foot")
# Degrees from the fitted rest, in each generated control's own axes. These are animation
# defaults. A missing Y range leaves roll to the existing swing-twist constraint.
TRUNK = {
    "hips": ((-55, 55), (-50, 50), (-40, 40)),
    "chest": ((-50, 60), (-50, 50), (-40, 40)),
    "spine_fk": ((-30, 35), (-30, 30), (-25, 25)),
    "spine_fk.001": ((-30, 35), None, (-25, 25)),
    "spine_fk.002": ((-30, 35), None, (-25, 25)),
    "spine_fk.003": ((-30, 35), None, (-25, 25)),
    "neck": ((-45, 55), None, (-40, 40)),
    "head": ((-45, 55), None, (-40, 40)),
}
PAIRED = {
    "shoulder": ((-45, 45), (-35, 35), (-45, 45)),
    "ORG-upper_arm": ((-155, 165), None, None),
    "ORG-hand": ((-35, 35), None, (-80, 80)),
    "ORG-thigh": ((-140, 50), None, (-70, 70)),
    "ORG-foot": ((-55, 55), None, (-30, 30)),
    # One shared ball joint can extend for push-off, but cannot reproduce
    # a deep curl of the individual toe tips. Keep downward motion gentle.
    # Keep room for axial roll. When the foot turns out, Rigify's IK heel
    # roll has a local Y component as it compensates to keep the toes still.
    "ORG-toe": ((-12, 50), (-12, 12), (-6, 6)),
}


def _hinge(pb, flex):
    """Rigify aligns local +X to the bend. Zero on the control already includes the rest bend."""
    a, b = pb.parent.bone, pb.bone
    axis = b.matrix_local.to_3x3().col[0]
    u, v = a.matrix_local.to_3x3().col[1], b.matrix_local.to_3x3().col[1]
    rest = max(0.0, math.degrees(math.atan2(u.cross(v).dot(axis), u.dot(v))))
    return (-rest, max(0.0, flex - rest)), None, (0, 0)


def _fingers(side):
    from .hand_rig import DEFAULT_LIMITS
    for digit, stem in rig_auto_fingers.CHAINS.items():
        role = "little" if digit == "PINKY" else digit.lower()
        for i, ranges in enumerate(DEFAULT_LIMITS[role], 1):
            spread = ranges["spread"]
            # Rigify uses positive local X for curl on both hands. Local Z points the
            # index toward the thumb on the left and away from it on the right.
            if side == "R":
                spread = (-spread[1], -spread[0])
            yield "ORG-%s.%02d.%s" % (stem, i, side), (ranges["flex"], ranges["twist"], spread)


def ranges(rig):
    yield from TRUNK.items()
    for side in ("L", "R"):
        # Rigify fans the metacarpals from the index to the little finger.
        # Fanning inward past rest drives the fingers through one another.
        spread = (-15, 0) if side == "L" else (0, 15)
        yield "palm." + side, ((-25, 25), (-30, 30), spread)
        for stem, bounds in PAIRED.items():
            yield stem + "." + side, bounds
        for stem, flex in (("ORG-forearm", 150), ("ORG-shin", 145)):
            name = stem + "." + side
            pb = rig.pose.bones.get(name)
            if pb and pb.parent:
                yield name, _hinge(pb, flex)
        yield from _fingers(side)


def variable(driver, rig, name="active", path='["%s"]' % SWITCH):
    var = driver.variables.new()
    var.name, var.type = name, 'SINGLE_PROP'
    target = var.targets[0]
    target.id = rig
    target.data_path = path
    target.use_fallback_value = True
    target.fallback_value = 0.0


def _make(rig, pb, bounds):
    c = pb.constraints.new('LIMIT_ROTATION')
    c.name, c.owner_space = NAME, 'LOCAL'
    # Flexion at elbows and fingers goes well past 90 degrees. Keep X out of
    # the middle Euler slot. At the wrist flexion uses Z and deviation uses X.
    c.euler_order = 'YXZ' if pb.name.startswith("ORG-hand.") else 'YZX'
    for axis, pair in zip("xyz", bounds):
        if pair is not None:
            setattr(c, "use_limit_" + axis, True)
            setattr(c, "min_" + axis, math.radians(pair[0]))
            setattr(c, "max_" + axis, math.radians(pair[1]))
    driver = c.driver_add("influence").driver
    driver.type = 'AVERAGE'
    variable(driver, rig)


def _curl(rig, drivers, stem, side, thumb, grip):
    """Use the master scale for a coupled curl. Keep Rigify's individual controls additive.

    The raw scale channel can pass through zero. Bound the master's request before it
    becomes a periodic rotation, leaving the native joint constraint to limit the sum.
    Only adapt the two known Rigify drivers on a new chain, never a user's existing rig.
    """
    from .hand_rig import DEFAULT_LIMITS
    master = rig.pose.bones.get("%s.01_master.%s" % (stem, side))
    if not master:
        return False
    pair = []
    for i in (2, 3):
        pb = rig.pose.bones.get("MCH-%s.%02d_drv.%s" % (stem, i, side))
        driver = drivers.get((pb.path_from_id("rotation_euler"), 0)) if pb else None
        if (not driver or driver.expression != "(1-sy)*pi" or len(driver.variables) != 1 or
                driver.variables[0].targets[0].data_path != master.path_from_id("scale") + ".y"):
            return False
        pair.append(driver)
    gain = 1.0 if thumb else 0.67
    master[FOLLOW] = gain
    master.id_properties_ui(FOLLOW).update(min=0.0, max=1.5, default=gain,
                                            description="Tip bend per unit of master curl")
    role = "thumb" if thumb else stem.removeprefix("f_")
    low, high = DEFAULT_LIMITS["little" if role == "pinky" else role][1]["flex"]
    request = "(1-sy)*180"
    if grip:
        from . import rig_auto_grip
        bend = rig_auto_grip.wire(rig, stem, side, pair)
        if not bend:
            return False
        request += "+%g*grip*travel" % bend
    curl = "max(%g,min(%g,%s))*pi/180" % (low, high, request)
    for i, driver in enumerate(pair):
        variable(driver, rig)
        if i:
            variable(driver, rig, "follow", master.path_from_id() + '["%s"]' % FOLLOW)
        driver.expression = "(%s)%s if active else (1-sy)*pi" % (curl, "*follow" if i else "")
    return True


def install(rig, hands=()):
    """Once, during the build's Undo transaction. No changes to existing or imported rigs."""
    from . import rig_auto_grip, rig_twist_pose
    rig[SWITCH] = True
    rig.id_properties_ui(SWITCH).update(default=True, description="Use the generated joint limits and finger coupling")
    missing, installed = [], []
    for name, bounds in ranges(rig):
        pb = rig.pose.bones.get(name)
        if pb is None:
            missing.append(name)
            continue
        _make(rig, pb, bounds)
        installed.append(name)
    drivers = {(f.data_path, f.array_index): f.driver for f in rig.animation_data.drivers}
    rig_auto_grip.properties(rig, hands)
    for side in ("L", "R"):
        for digit, stem in rig_auto_fingers.CHAINS.items():
            if not _curl(rig, drivers, stem, side, digit == "THUMB", side in hands):
                missing.append("%s.01_master.%s" % (stem, side))
        for limb in ("upper_arm", "thigh"):
            settings = rig.pose.bones.get(limb + "_parent." + side)
            if settings and "IK_Stretch" in settings.keys():
                settings["IK_Stretch"] = 0.0
    twisted, skipped = rig_twist_pose.add(rig)
    rig.update_tag(refresh={'DATA'})
    return {"limited": installed, "twist": twisted, "skipped": missing + skipped}


def retarget_hinges(rig, roles):
    """Snapshot the active elbow and knee frames once per bake. Leave edited axes and free joints alone."""
    if not rig.get(SWITCH):
        return []
    from .rig_twist import joint_bone
    bones = rig.data.bones
    hinges = []
    for side in ("Left", "Right"):
        for part in ("Arm", "Leg"):
            upper = roles.get(side + "Upper" + part)
            lower = roles.get(side + "Lower" + part)
            if not upper or not lower:
                continue
            a, b = bones[joint_bone(rig, upper)], bones[joint_bone(rig, lower)]
            c = rig.pose.bones[b.name].constraints.get(NAME)
            if (b.parent != a or not c or c.type != 'LIMIT_ROTATION' or not c.enabled or c.influence < 0.999 or
                    c.owner_space != 'LOCAL' or c.euler_order != 'YZX' or not c.use_limit_x or not c.use_limit_z
                    or c.min_z != 0 or c.max_z != 0 or c.min_x > c.max_x):
                continue
            # From each deform role's orientation to the original joint's orientation. The
            # upper link's frame for the lower joint already includes the fitted rest bend.
            first = bones[upper].matrix_local.to_3x3().transposed() @ b.matrix_local.to_3x3()
            second = bones[lower].matrix_local.to_3x3().transposed() @ b.matrix_local.to_3x3()
            hinges.append((upper, lower, first, second, c.min_x, c.max_x))
    return hinges


def fit_hinges(hinges, desired):
    """Best equal-error fit for a source joint outside the target hinge plane.

    Project the lower direction onto the permitted arc. Split the residual rotation
    between the two segments so neither bears the entire error. The resulting lower
    direction is on the hinge of the rotated upper segment. No roll is requested here.
    """
    if not hinges:
        return
    from mathutils import Quaternion, Vector
    for upper, lower, first, second, low, high in hinges:
        if upper not in desired or lower not in desired:
            continue
        a, b = desired[upper][1], desired[lower][1]
        frame = a.to_3x3() @ first
        target = b.to_3x3() @ second.col[1]
        direction = frame.transposed() @ target
        bend = min(high, max(low, math.atan2(direction.z, direction.y)))
        projected = frame @ Vector((0.0, math.cos(bend), math.sin(bend)))
        if (target - projected).length < 1e-5 or projected.dot(target) < -0.99999:
            continue
        half = Quaternion().slerp(projected.rotation_difference(target), 0.5).to_matrix().to_4x4()
        desired[upper] = ("rotation", half @ a)
        desired[lower] = ("rotation", half.transposed() @ b)
