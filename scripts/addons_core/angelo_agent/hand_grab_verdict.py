# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What Hand Grab says when a solved grab is not offered (``hand_prop_settle.verdict``): the refusal the agent reads
(English, with the digits and depths) and the person's translated sentence built from its details."""

from .refusal_codes import RefusalError
from .ui_text import iface_, list_join, n_, rpt_

PART_NAMES = {"thumb": n_("thumb"), "index": n_("index finger"), "middle": n_("middle finger"),
              "ring": n_("ring finger"), "little": n_("little finger"), "palm": n_("palm")}
PAST_CLEARANCE = n_("Hand grab stopped: the prop would stay up to {depth} mm inside the {parts}, however the fingers "
                    "open. Nothing was posed; move the prop out of the hand's way")
UNCONTROLLED = n_("Hand grab stopped: no control of this rig turns {bones}. Nothing was posed; pose the bones that "
                  "drive them")
OUTSIDE = n_("Hand grab stopped: a control of this rig also moves {bones}. Nothing was posed; pose those fingers with "
             "their own controls")
SWITCH = n_("Hand grab stopped: this rig's fingers follow their controls only with {switches} set. Nothing was posed; "
            "set it and grab again")
AT_FRAME = n_("At frame {frame}: {reason}")
MISSED = n_("Hand grab stopped: no finger reached the prop. Nothing was posed; move the prop into the hand's reach")
UNEVEN_SCALE = n_("Hand grab stopped: the armature is scaled unevenly, so a clearance in millimetres has no single "
                  "length. Nothing was posed; apply the armature's scale and grab again")
UNVERIFIABLE = n_("Hand grab stopped: it cannot tell which part of the displayed mesh is the hand, so it cannot "
                  "check the clearance. Nothing was posed")
BLOCKERS = {   # what keeps the shown mesh from being checked (hand_grab_displayed.blocker), named for the person
    "modifier": n_("Hand grab stopped: it cannot check the pose on the mesh Angelo shows with the modifier "
                   "“{name}”. Nothing was posed; apply it or turn it off in the viewport, then grab again"),
    "instancing": n_("Hand grab stopped: “{name}” shows instances, which it cannot check. Nothing was posed; make "
                     "them real or turn instancing off, then grab again"),
    "copy": n_("Hand grab stopped: the modifier “{name}” shows a copy of the hand right next to it, so it cannot "
               "tell which is the hand. Nothing was posed; turn it off in the viewport or move the copy away, then "
               "grab again"),
    "prop": n_("Hand grab stopped: the prop “{name}” shows geometry that is not a mesh, or instances it cannot "
               "check. Nothing was posed; make them real, then grab again"),
    "simulation": n_("Hand grab stopped: a simulation moves “{name}”, and a grab run by Angelo's agent cannot replay "
                     "it. Nothing was posed; run Hand Grab from its card, or bake or apply the simulation, then grab "
                     "again"),
    "nested": n_("Hand grab stopped: “{name}”, inside the prop, instances its children on its vertices or faces, "
                 "which it cannot check. Nothing was posed; make them real or turn that instancing off, then grab "
                 "again"),
    "hidden": n_("Hand grab stopped: Angelo hides the mesh of “{name}” in the viewport (Show Emitter or Show "
                 "Instancer is off), so there is no surface to check. Nothing was posed; turn it on, then grab "
                 "again"),
}


def person_reason(error):
    """The person's sentence for a refusal (``_person_reason``), placed at its frame for a bake."""
    details = getattr(error, "details", None) or {}
    reason = _person_reason(error, details)
    if details.get("frame") is not None and details.get("grab_status"):
        return rpt_(AT_FRAME, frame=str(details["frame"]), reason=reason)
    return reason


def _person_reason(error, details):
    """The person's sentence for a refusal: a grab that is not ``clear`` (``grab_refusal``) in the interface
    language, any other refusal as raised."""
    if details.get("grab_status") == "missed":
        return rpt_(MISSED)
    if details.get("grab_status") == "uneven_scale":
        return rpt_(UNEVEN_SCALE)
    if details.get("grab_status") == "unverifiable":
        blocker = BLOCKERS.get(details.get("blocker"))
        return rpt_(blocker, name=str(details.get("name") or "")) if blocker else rpt_(UNVERIFIABLE)
    if details.get("grab_status") == "outside":
        return rpt_(OUTSIDE, bones=list_join([str(b) for b in details.get("bones", ())]))
    if details.get("grab_status") == "switch":
        return rpt_(SWITCH, switches=list_join([str(b) for b in details.get("switches", ())]))
    if details.get("grab_status") == "uncontrolled":
        return rpt_(UNCONTROLLED, bones=list_join([str(b) for b in details.get("bones", ())]))
    if details.get("grab_status") == "penetrating":
        names = [iface_(PART_NAMES[role]) for role in details.get("parts", ()) if role in PART_NAMES]
        return rpt_(PAST_CLEARANCE, parts=list_join(names), depth="%.2f" % float(details.get("depth_mm", 0.0)))
    return str(error)


def grab_refusal(res, clearance, frame=None):
    """The refusal for a solved grab that is not ``clear`` (``hand_prop_settle.verdict``): a digit left past the
    clearance asked for, or a wrap that reached nothing. Its details carry what the person's message names. Depths
    (armature units) are reported in scene millimetres by ``res["mm_per_unit"]`` (``hand_grab_verify.mm_per_unit``)."""
    hand = res["hand"]
    where = "" if frame is None else " at frame %s" % frame  # i18n: model-facing tool result
    if res["status"] == "missed":
        gap = res.get("min_gap_finger_radii")
        return RefusalError(
            "Hand grab on hand %r%s reached nothing: no finger came within the clearance of the prop "  # i18n: model-facing tool result
            "(nearest gap %s finger radii). Move the prop into the hand's reach (toward the palm and fingers)."
            % (hand, where, "unknown" if gap is None else gap),
            code="CHECK_FAILED", details={"grab_status": "missed", "hand": hand, "frame": frame})
    past, per_unit = res["past_clearance"], float(res["mm_per_unit"])
    worst_mm = max(d["depth_meters"] for d in past) * per_unit
    names = ", ".join("%s %.2f mm" % (d["role"], d["depth_meters"] * per_unit) for d in past)
    return RefusalError(
        "Hand grab on hand %r%s cannot keep the prop out of: %s (deepest vertex inside it, with each finger "  # i18n: model-facing tool result
        "opened as far as its joints allow; clearance asked %.3g finger radii). Nothing was posed. Move the prop "
        "out of the hand's way (off the palm, or along the fingers), or leave those digits out (digits)."
        % (hand, where, names, clearance),
        code="CHECK_FAILED",
        details={"grab_status": "penetrating", "hand": hand, "frame": frame, "parts": [d["role"] for d in past],
                 "depth_mm": round(worst_mm, 2),
                 "depths_mm": {d["role"]: round(d["depth_meters"] * per_unit, 2) for d in past}})
