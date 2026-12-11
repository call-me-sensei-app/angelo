# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What Hand Grab checks once a frame's pose is written: the verdict on the pose Blender shows.

The solver predicts skin with its own forward model; an Armature modifier option it does not model (preserve volume,
a mask), a control that lands off, a prop that moves with the rig or a second hand changing the body can each make
the written pose differ. After every hand of a frame is written (``check_frame``), the rig is read again and so are
the props, and each hand is judged on that: every active digit and the palm within the clearance
(``hand_prop_settle.verdict``), and no deforming bone outside the grabbed digits moved. Any failure refuses the whole
grab; the caller puts the pose back.
"""

import math

import numpy as np

from . import hand_prop_contact as P, hand_prop_digits as D, hand_prop_settle as Z
from .hand_grab_verdict import grab_refusal
from .refusal_codes import RefusalError

MOVED = 1e-5        # armature units: a deforming bone this far off its matrix has moved
LANDED_DEGREES = 2.0   # a released joint this near its solved orientation landed


ENTRY_KEYS = (   # a solved hand as a receipt reports it (hand_grab_ops); keys a result lacks are left out
    "hand", "mode", "grip_style", "contacted_digits", "max_penetration_finger_radii",
    "robust_max_penetration_finger_radii", "min_gap_finger_radii", "clamped_to_limits", "outside_limits",
    "finger_self_contacts", "fingertips_in_palm_finger_radii", "digits", "evaluations", "complete", "seconds",
    "status", "past_clearance", "opened_rest_curl", "palm_depth_finger_radii", "clearance_used", "measured_on",
    "controls", "controls_off_degrees", "mm_per_unit",
)


UNEVEN = 1e-3      # relative difference of the armature's axis scales past which a millimetre is not one length


def axis_scales(armature):
    """(largest, smallest) scale of the armature's world matrix along any direction (its singular values)."""
    s = np.linalg.svd(np.array(armature.matrix_world, dtype=np.float64)[:3, :3], compute_uv=False)
    return float(s.max()), float(s.min())


def mm_per_unit(unit_scale, armature):
    """Scene millimetres one armature-space unit spans, at most (Unit Scale: one Blender unit is that many metres;
    the armature's largest axis scale, so a reported depth is never smaller than the one shown)."""
    return 1000.0 * float(unit_scale or 1.0) * axis_scales(armature)[0]


def clearance_for(params, hand_skin, armature, clearance):
    """The clearance in this hand's finger radii: ``params["clearance_mm"]`` (millimetres, the card's presets) in the
    scene's units (``params["unit_scale"]``) converted by the hand's finger radius and the armature's scale, else
    ``clearance`` as given. Never capped: a large gap on a small hand is that hand's gap. An armature scaled unevenly
    has no single millimetre in its space (a gap would be one length along one axis and another along the next), so
    a millimetre clearance is refused there."""
    mm = params.get("clearance_mm")
    if mm is None or mm < 0:
        return clearance
    largest, smallest = axis_scales(armature)
    if largest - smallest > UNEVEN * largest:
        raise RefusalError(
            "Hand grab cannot keep a clearance in millimetres on armature %r: it is scaled unevenly (%.4g to %.4g), "  # i18n: model-facing tool result
            "so a millimetre is a different length along each axis. Nothing was posed; apply its scale (Object > "
            "Apply > Scale) or give the clearance in finger radii" % (armature.name[:64], smallest, largest),
            code="UNSUPPORTED", details={"grab_status": "uneven_scale"})
    return max(0.0, float(mm) / mm_per_unit(params.get("unit_scale"), armature)
               / max(hand_skin.finger_radius, 1e-12))


def deform_matrices(armature):
    """{deforming bone: evaluated armature-space matrix} now (the rig evaluated)."""
    return {pb.name: np.array(pb.matrix, dtype=np.float64) for pb in armature.pose.bones if pb.bone.use_deform}


def _membership(contact, n):
    """Per compact hand-skin vertex: the digit measuring it (-1: none, as the solve's contact left it out), its
    phalanx (index in ``PHALANX_NAMES``, -1: none) and whether it may meet the body itself (self-body mask)."""
    digit, phalanx, body = np.full(n, -1, dtype=np.int64), np.full(n, -1, dtype=np.int64), np.ones(n, dtype=bool)
    for k, verts in contact.digit_vertices.items():
        digit[verts] = k
        body[verts] = contact.digit_self_body_mask[k]
        for i, name in enumerate(contact.PHALANX_NAMES):
            if name in contact.phalanx_vertices[k]:
                phalanx[contact.phalanx_vertices[k][name]] = i
    return digit, phalanx, body


def measure(res, points, source, prop_surf, is_self, shell, clearance, labels=None):
    """Measure the solved grab ``res`` on ``points`` (armature space), each the displayed vertex of hand-skin vertex
    ``source`` (the solve's own skin, so every per-vertex mask stays on the vertex it was made for; several points may
    come from one vertex): each digit's depth, gap, phalanges and contact, the palm, the hand's aggregates and the
    verdict, in place. One rule for every read: the props' contact rules (shell thickness, back depth, reach) and
    the solve's exemptions on the body itself. ``labels``
    (``hand_grab_displayed.Displayed.hand`` on a mesh whose modifiers build vertices) give each point's digit,
    phalanx, body mask, sureness and palm directly instead of ``source``."""
    hs = res["solver"].hs
    contact = P.PropContact(hs, prop_surf, open_shell_thickness=shell)
    solved = res.get("contact")
    if is_self and solved is not None:
        # The solve's own exemptions on the same hand skin: which skin rests in the body was decided once, on the
        # solve's reference, never again against the body as the grab left it.
        for name in ("digit_vertices", "digit_self_body_mask", "phalanx_vertices", "phalanx_self_body_mask",
                     "from_joint_vertices"):
            setattr(contact, name, getattr(solved, name))
    if labels is not None:
        point_digit, point_phalanx = labels["digit"], labels["phalanx"]
        in_phalanx = labels.get("in_phalanx")
        point_body, sure, palm_rows = labels["may_meet_body"], labels["sure"], labels["palm"]
    else:
        digit_of, phalanx_of, body_ok = _membership(contact, len(hs.mesh_index))
        point_digit, point_phalanx = digit_of[source], phalanx_of[source]
        in_phalanx = None
        point_body = body_ok[source]   # the solve's own mask (a grab of the body is checked vertex for vertex)
        sure = np.ones(len(source), dtype=bool)
        palm_rows = np.isin(source, hs.part_vertices(Z.PALM))
    contacted, worst, active, raw = [], 0.0, [], {}
    for k, d in enumerate(res["digits"]):
        mine = point_digit == k
        m = contact.measure_points(points[mine], self_body_mask=point_body[mine])   # depth: every possible source
        g = contact.measure_points(points[mine & sure], self_body_mask=point_body[mine & sure])   # contact: sure
        phalanges = {}
        for i, name in enumerate(contact.PHALANX_NAMES[:len(hs.hand.digits[k].joints)]):
            sel = mine & (in_phalanx[:, i] if in_phalanx is not None and i < in_phalanx.shape[1]
                          else point_phalanx == i)
            pm = contact.measure_points(points[sel], self_body_mask=point_body[sel])
            pg = contact.measure_points(points[sel & sure], self_body_mask=point_body[sel & sure])
            phalanges[name] = {
                "gap_finger_radii": None if not math.isfinite(pg["gap_radii"]) else round(pg["gap_radii"], 4),
                "depth_finger_radii": round(pm["max_vertex_depth_radii"], 4)}
        d["depth_finger_radii"] = round(m["max_vertex_depth_radii"], 4)
        d["depth_meters"] = round(m["depth_meters"], 5)
        d["gap_finger_radii"] = None if not math.isfinite(g["gap_radii"]) else round(g["gap_radii"], 4)
        d["gap_meters"] = None if not math.isfinite(g["gap_meters"]) else round(g["gap_meters"], 5)
        d["phalanges"] = phalanges
        d["robust_depth_finger_radii"] = round(m["depth_radii"], 4)
        near = math.isfinite(g["contact_sd_radii"]) and g["contact_sd_radii"] <= clearance + D.CONTACT_BAND
        d["contacted"] = bool(near and m["max_vertex_depth_radii"] <= Z.allowed_depth(clearance))
        raw[d["role"]] = m["max_vertex_depth_radii"]
        if d["active"]:
            active.append((m, g))
            worst = max(worst, d["depth_finger_radii"])
            if d["contacted"]:
                contacted.append(d["role"])
    res["contacted_digits"] = contacted
    res["max_penetration_finger_radii"] = round(worst, 4)
    gaps = [g["gap_radii"] for _m, g in active if math.isfinite(g["gap_radii"])]
    res["min_gap_finger_radii"] = round(min(gaps), 4) if gaps else None
    res["robust_max_penetration_finger_radii"] = round(max((m["depth_radii"] for m, _g in active), default=0.0), 4)
    palm = Z.palm_depth_points(contact, points[palm_rows])
    res["palm_depth_finger_radii"] = round(palm[0], 4)
    res["status"], res["past_clearance"] = Z.verdict(res["mode"], res["digits"], clearance, palm, raw,
                                                     grip_style=res.get("grip_style"))


def evaluated_report(res, mesh_positions, prop_surf, is_self, shell, clearance):
    """``measure`` on the mesh's own vertices (``mesh_positions``: every mesh vertex, vertex for vertex)."""
    hs = res["solver"].hs
    measure(res, mesh_positions[hs.mesh_index], np.arange(len(hs.mesh_index), dtype=np.int64), prop_surf, is_self,
            shell, clearance)


def unknown_inside(shown, hand_points, contact, clearance):
    """Displayed geometry of unknown owner near the hand (a vertex the mesh does not explain, or what the skin shows
    besides its mesh: ``Displayed.unknown``) inside a collider past
    the clearance, by the props' own contact rules (``contact``: the caller's shell,
    reach and back depth) and the body itself included: it may be the hand's, so the grab cannot be certified.
    Returns its deepest depth (armature units) or 0."""
    prop_surf, r = contact.prop, contact.r
    if prop_surf is None or prop_surf.empty or not len(hand_points):
        return 0.0
    lo = np.maximum(prop_surf.bbox_min - contact.reach_m, hand_points.min(axis=0) - 2.0 * r)
    hi = np.minimum(prop_surf.bbox_max + contact.reach_m, hand_points.max(axis=0) + 2.0 * r)
    unknown = shown.unknown()
    unknown = unknown[np.all((unknown >= lo) & (unknown <= hi), axis=1)]
    if not len(unknown):
        return 0.0
    sd, _, _ = prop_surf.signed_distance(unknown, reach=contact.reach_m, max_back_depth=contact.max_back_m,
                                         open_shell_thickness=contact.open_shell_m)
    sd = sd[np.isfinite(sd)]
    depth = max(0.0, -float(sd.min())) if len(sd) else 0.0
    return depth if depth > Z.allowed_depth(clearance) * r else 0.0


def check_frame(win, armature, mesh_obj, rig_args, solved, before, props, has_self, shell, clearance, frame=None):
    """Judge a written frame (``solved``: [(hand name, solve result)] of every hand written, ``before``: the
    deforming bones' matrices before any was): refuses (RefusalError) a deforming bone outside the written digits
    that moved, or a hand whose verdict on the evaluated pose is not ``clear``; the results' digits, palm and status
    become the evaluated ones."""
    from . import hand_grab_drive as HD, hand_grab_read as R   # Blender-side (bpy) readers, loaded when checking
    from .rig_read import Rig
    win.view_layer.update()
    rig = Rig.of(win, armature, mesh_obj, rig_args)
    skel = rig.skeleton
    mine = set()
    for _name, res in solved:
        for j in res["written_joints"]:
            mine.update(skel.names[b] for b in skel.subtree(j))
    moved = sorted(name for name, m in before.items() if name not in mine and name in armature.pose.bones
                   and np.max(np.abs(np.array(armature.pose.bones[name].matrix) - m)) > MOVED)
    if moved:
        raise RefusalError(
            "Hand grab would move bones outside the grabbed fingers (%s): a control of this rig also drives them. "  # i18n: model-facing tool result
            "Nothing was posed; pose those fingers with their own controls" % ", ".join(n[:64] for n in moved[:6]),
            code="CHECK_FAILED", details={"grab_status": "outside", "bones": moved[:8], "frame": frame})
    # Each written joint must sit where the solve put it (a constraint, a Limit Rotation, can hold a finger: a release
    # would report success with it still closed); for a wrap or resolve the clearance below judges the outcome.
    for _name, res in solved:
        if res["mode"] != "RELEASE":
            continue
        landed = HD.landed(armature, res["solver"].skel, res["posed"], res["written_joints"])
        off = [n for n, deg in landed.items() if deg > LANDED_DEGREES]
        if off:
            raise RefusalError(
                "Hand grab could not release %s: a constraint holds them; pose the bones that drive them"  # i18n: model-facing tool result
                % ", ".join(n[:64] for n in off[:6]), code="UNSUPPORTED",
                details={"grab_status": "uncontrolled", "bones": off[:8], "frame": frame})
    if not props:
        return
    from . import hand_grab_displayed as HDS
    try:
        shown = HDS.read(win, rig, triangles=has_self, hands=[
            (res["solver"].hs, _rests_in_body(res) if has_self else None) for _name, res in solved
            if res["mode"] != "RELEASE"])
    except HDS.Unverifiable as error:
        raise _unverifiable(error, frame) from None
    shared = None
    if not has_self:
        shared, _ = R.read_prop_surface(win.view_layer.depsgraph, armature, props, rig_mesh=mesh_obj, rig=rig)
    for name, res in solved:
        if res["mode"] == "RELEASE":
            continue
        hs = res["solver"].hs
        if has_self:
            # The body as Blender displays it is the collider, the hand's own region left out.
            surf, is_self = R.read_prop_surface(win.view_layer.depsgraph, armature, props, rig_mesh=mesh_obj,
                                                hand_skin=hs, rig=rig, self_surface=(
                                                    shown.points, shown.triangles, shown.region_mask(hs)))
        else:
            surf, is_self = shared, False
        hand_clear = res.get("clearance_used", clearance)
        res["measured_on"] = shown.measured_on
        points, source, labels = shown.hand(hs)
        measure(res, points, source, surf, is_self, shell, hand_clear, labels=labels)
        if unknown_inside(shown, points, P.PropContact(hs, surf, open_shell_thickness=shell), hand_clear):
            raise _unverifiable(HDS.Unverifiable("displayed geometry near the hand that no vertex of the mesh accounts "
                                                 "for lies inside the prop"), frame)
        if res["status"] != "clear":
            raise grab_refusal(res, hand_clear, frame)


def _rests_in_body(res):
    """The solve's rest exemption on the body itself as one compact mask (True: the vertex rests in the body)."""
    solved, hs = res.get("contact"), res["solver"].hs
    out = np.zeros(len(hs.mesh_index), dtype=bool)
    if solved is not None:
        for k, verts in solved.digit_vertices.items():
            out[verts[~np.asarray(solved.digit_self_body_mask[k], dtype=bool)]] = True
    return out


def _unverifiable(error, frame=None):
    """The refusal for a pose Hand Grab cannot check (``hand_grab_displayed.Unverifiable``): its details name what
    blocks the check (``blocker``: modifier, instancing or body; ``name``) for the person's message."""
    return RefusalError(
        "Hand grab cannot check the pose Blender shows: %s. Nothing was posed; apply that or turn it off in the "  # i18n: model-facing tool result
        "viewport, then grab again" % error, code="UNSUPPORTED",
        details={"grab_status": "unverifiable", "frame": frame, "blocker": getattr(error, "kind", None),
                 "name": getattr(error, "name", None)})


def displayed_reads_once(mesh_obj):
    """Whether every frame's check reads the skin as already evaluated (every modifier, shown or not on this frame,
    keeps the vertices), not by writing and removing the parts (two more evaluations): a modifier off now may be
    turned on at a later frame of a bake."""
    from . import hand_grab_displayed as HDS
    return {m.type for m in mesh_obj.modifiers} <= HDS.KEEPS_VERTICES


def require_checkable(mesh_obj, has_self):
    """Refuse before solving what ``check_frame`` could not check (``hand_grab_displayed.blocker``)."""
    from . import hand_grab_displayed as HDS
    try:
        HDS.require_checkable(mesh_obj, deform_only=has_self)
    except HDS.Unverifiable as error:
        raise _unverifiable(error) from None
