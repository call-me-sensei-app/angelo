# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers' receipts (doc/angelo/rigging.rst, "Rig from Markers"), one translated sentence per case, never
sentences joined: what more there is to say comes as its own report (``extra``).

``rigged`` says the rig, that Rigify was turned on in the person's preferences when it was, the hollow markers built
without being moved (their labels, shown translated), and, while a finger has no fingertip marker set, that those
fingers follow the hand's line (``rig_auto_fingers``: unset fingertips are never fitted). ``extra`` says, each in its
own report, the meshes beside the character left out of the rig, the parent the mesh kept and the joints given
twist limits (``rig_twist``). ``proposal`` is the
agent's ``angelo.auto_rig_propose``: marker ids for the agent to relay, and that the person checks every marker and
builds; ``found_notes`` passes the finder's own doubts on (a robe's legs, a facing assumed).
"""

from . import rig_auto_fingers
from .ui_text import iface_, rpt_


def _unset(result):
    measured = result.get("measured_hands", ())
    return any(name[-1] not in measured and name not in (result.get("markers") or {})
               for name in rig_auto_fingers.MARKERS)


def rigged(obj, result, guessed=()):
    fields = {"mesh": obj.name, "rig": result["rig"]}
    turned_on, unset = bool(result.get("rigify_turned_on")), _unset(result)
    if guessed:
        names = ", ".join(iface_(name) for name in guessed)
        if turned_on and unset:
            return rpt_("Rigged {mesh} with {rig}; Rigify was turned on in Preferences > Add-ons. These markers were "
                        "guesses or looked doubtful and were never moved: {names}. Fingers without a fingertip marker "
                        "follow the hand's line: place their fingertips in Rig from Markers (F frames a hand) if they are "
                        "spread or curled", names=names, **fields)
        if turned_on:
            return rpt_("Rigged {mesh} with {rig}; Rigify was turned on in Preferences > Add-ons. These markers were "
                        "guesses or looked doubtful and were never moved: {names}", names=names, **fields)
        if unset:
            return rpt_("Rigged {mesh} with {rig}. These markers were guesses or looked doubtful and were never "
                        "moved: {names}. Fingers without a fingertip marker follow the hand's line: place their "
                        "fingertips in Rig from Markers (F frames a hand) if they are spread or curled", names=names, **fields)
        return rpt_("Rigged {mesh} with {rig}. These markers were guesses or looked doubtful and were never moved: "
                    "{names}", names=names, **fields)
    if turned_on and unset:
        return rpt_("Rigged {mesh} with {rig}; Rigify was turned on in Preferences > Add-ons. Fingers without a "
                    "fingertip marker follow the hand's line: place their fingertips in Rig from Markers (F frames a hand) if "
                    "they are spread or curled", **fields)
    if turned_on:
        return rpt_("Rigged {mesh} with {rig}; Rigify was turned on in Preferences > Add-ons", **fields)
    if unset:
        return rpt_("Rigged {mesh} with {rig}. Fingers without a fingertip marker follow the hand's line: place their "
                    "fingertips in Rig from Markers (F frames a hand) if they are spread or curled", **fields)
    return rpt_("Rigged {mesh} with {rig}", **fields)


def extra(obj, result):
    """The receipt's further reports: separate parts left out, the parent kept, and the twist limits set."""
    out = []
    if result.get("left_out"):
        out.append(rpt_("Not rigged with {mesh}, as separate objects: {names}. Join them to it (Ctrl+J) before "
                        "rigging, or parent them to the rig's bones", mesh=obj.name,
                        names=", ".join(result["left_out"])))
    if result.get("parent"):
        out.append(rpt_("{mesh} keeps its parent {parent}, and {rig} is parented to it too: moving {parent} moves "
                        "both", mesh=obj.name, parent=result["parent"], rig=result["rig"]))
    if result.get("twist_limits"):
        out.append(rpt_("Each joint of {rig} now has a body's twist range, which posing and retargeting use: edit "
                        "the ranges in the armature's Twist Limits panel", rig=result["rig"]))
        if result.get("twist_check"):
            import bpy
            from .rig_twist_ui import unclear
            rig = bpy.data.objects.get(result["rig"])
            if rig is not None:
                out.append(unclear(rig, set(result["twist_check"])))
    elif "twist_limits" in result:   # None: setting them failed; an empty list: no joint they apply to.
        out.append(rpt_("Twist limits were not set on {rig}: set them with Set Twist Limits", rig=result["rig"]))
    if result.get("measured_hands"):
        out.append(rpt_("Fitted the separated fingers on {hands}. Check the fingertip markers with F",
                        hands=", ".join(result["measured_hands"])))
    if result.get("joint_limits"):
        out.append(rpt_("Joint limits are on for {rig}. Edit or disable them in Armature Data > Joint Limits",
                        rig=result["rig"]))
        travel = result["joint_limits"].get("grip", {})
        if any(travel.values()):
            out.append(rpt_("Use the Grip sliders in Joint Limits to close the measured hands. Check contact "
                            "again after editing the pose or Grip Travel"))
        if any(not value for value in travel.values()):
            out.append(rpt_("A hand touched itself at the first sample. Check its pose before increasing Grip Travel"))
        toes = result["joint_limits"].get("toes")
        if toes:
            out.append(rpt_("Individual toes fitted on {sides}. Animate them in Joint Limits > Toe Controls",
                            sides=", ".join(toes)))
        if toes is not None and len(toes) < 2:
            out.append(rpt_("Kept the shared toe joint only on {sides}. Check for shoes, joined toes or conflicting "
                            "vertex groups", sides=", ".join(s for s in ("L", "R") if s not in toes)))
        skipped = result["joint_limits"]["skipped"]
        if skipped:
            out.append(rpt_("Check these joints where a posing limit could not be installed on {rig}. {bones}",
                            rig=result["rig"], bones=", ".join(skipped)))
    return out


def proposed_mesh(context):
    """The one mesh in the view layer with proposed markers and no rig yet, or None."""
    from . import rig_auto
    meshes = [o for o in context.view_layer.objects if o.type == 'MESH' and o.get(rig_auto.MARKERS_KEY)
              and not any(m.type == 'ARMATURE' for m in o.modifiers)]
    return meshes[0] if len(meshes) == 1 else None


def prefill_pose_targets(operator, obj, pose_targets):
    """Pre-fill Pose Body target coordinates from ``obj``'s current role bones and ensure a default target."""
    from . import body_pose
    try:
        roles, _mapping, _facts = body_pose.role_map(obj)
    except Exception:
        roles = {}
    first = None
    for item, role, prop in pose_targets:
        bone_name = roles.get(role)
        pb = obj.pose.bones.get(bone_name) if bone_name else None
        if pb is not None:
            setattr(operator, prop, tuple(obj.matrix_world @ pb.head))
            first = first or item
    if not operator.targets:
        operator.targets = {'RIGHT_HAND'} if "RightHand" in roles else ({first} if first else {'HIPS'})


def hollow_markers(context, obj, use_markers):
    """The labels of the markers a build from Python (never an agent) uses without the person having checked them."""
    from . import rig_auto, rig_auto_markers, rig_auto_review
    if obj is None or obj.type != 'MESH':
        return []
    try:
        found = rig_auto.find_landmarks(context, obj)
    except ValueError:
        return []
    if use_markers:
        _world, guessed, check, _placed = rig_auto_markers._complete(context, obj, found)
    else:
        markers, guessed = rig_auto_review.complete(found.points, found.body)
        check = set(rig_auto_review.doubtful(markers, found.body))
    return [rig_auto_markers.LABELS[name] for name in sorted(guessed | check)]


def found_notes(notes):
    """The finder's own doubts for the agent (the receipt of a proposal), or None."""
    return rpt_("While finding the joints: {notes}", notes="; ".join(notes)) if notes else None


def proposal(mesh, given, guessed, doubtful, kept):
    none = iface_("none")
    fields = dict(mesh=mesh, guessed=", ".join(guessed) or none, doubtful=", ".join(doubtful) or none, kept=kept)
    if given:
        return rpt_("Markers proposed for {mesh}; nothing is rigged. Placed where the agent said: {given}. "
                    "Guessed: {guessed}. Doubtful: {doubtful}. Kept where the person placed them: {kept}. Ask the "
                    "person to check every marker in Rig from Markers (chat bar + > Rig > Rig from Markers, with "
                    "{mesh} selected) "
                    "and build", given=", ".join(given), **fields)
    return rpt_("Markers proposed for {mesh}; nothing is rigged. Guessed: {guessed}. Doubtful: {doubtful}. Kept "
                "where the person placed them: {kept}. Ask the person to check every marker in Rig from Markers "
                "(chat bar + > Rig > Rig from Markers, with {mesh} selected) and build", **fields)
