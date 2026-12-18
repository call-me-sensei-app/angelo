# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Winding preflight rule definitions and finding emission (keeps engine_rules.py under 500 lines)."""

_REMEDIES = {
    None: "Recalculate face normals outward",
    "negative_scale": "Apply object scale first (Ctrl+A > Scale), then recalculate face normals outward",
    "custom_normals": "Clear custom split normals or fix winding in Edit Mode (Mesh > Normals > Recalculate Outside)",
    "modifier_generated": "Check modifiers that flip or generate geometry (Mirror, Solidify) or fix the base mesh",
    "shared_mesh": "Make the mesh single-user or fix face winding on the shared mesh datablock in Edit Mode",
    "linked_or_override": "Fix face winding in the linked source file",
    "non_orientable": "Split or repair the non-orientable surface in Edit Mode before recalculating normals",
}


def winding_rules(warn, info, targets):
    """Rule table entries merged into ``engine_rules.RULES``."""
    return {
        "flipped_faces": (
            warn, "{subject}: {detail}; {impact}", "{remedy}", "backface_culling", targets, None,
        ),
        "flipped_faces_skipped": (
            info,
            "{subject}: winding check skipped ({triangles:,} triangles exceeds the {limit:,}-triangle preflight cap)",
            "Inspect face orientation in Viewport Overlays > Face Orientation or decimate before export",
            "backface_culling", targets, None,
        ),
    }


def emit_winding_finding(rules, obj, fmt):
    """Emit ``flipped_faces`` or ``flipped_faces_skipped`` findings with structured facts."""
    winding = obj.get("winding")
    if not winding:
        return
    if winding.get("skipped"):
        if not rules.applies("flipped_faces_skipped"):
            return
        triangles = int(winding.get("triangles", 0))
        limit = int(winding.get("limit", 500_000))
        rules.add(
            "flipped_faces_skipped", obj["name"],
            "winding check within %s-triangle cap" % f"{limit:,}",
            "skipped at %s triangles" % f"{triangles:,}",
            fixable=False, triangles=triangles, limit=limit,
        )
        rules.found[-1]["facts"].update({
            "skipped": True, "triangles": triangles, "limit": limit,
            "skip_reason": winding.get("skip_reason", "triangle_limit"),
        })
        return
    if not rules.applies("flipped_faces"):
        return
    parts = []
    if winding.get("inward_shells"):
        shells = int(winding["inward_shells"])
        inward_faces = int(winding.get("inward_faces", 0))
        parts.append("%d inward-facing closed %s (%d %s)" % (
            shells, "shell" if shells == 1 else "shells",
            inward_faces, "face" if inward_faces == 1 else "faces",
        ))
    if winding.get("flipped_faces"):
        flips = int(winding["flipped_faces"])
        parts.append("%d %s with flipped winding" % (flips, "face" if flips == 1 else "faces"))
    if winding.get("non_orientable"):
        parts.append("non-orientable surface")
    detail = ", ".join(parts) or "inconsistent face winding"
    blocker = winding.get("fix_blocker")
    fix_safe = bool(winding.get("fix_safe")) and blocker is None
    remedy = _REMEDIES.get(blocker, _REMEDIES[None])
    if fmt == "GLB" and winding.get("double_sided"):
        impact = ("its glTF material is double-sided so backfaces stay visible, "
                  "but flipped normals still invert shading and lighting")
    else:
        impact = "game engines cull back faces by default, so these faces render invisible or inside-out"
    rules.add(
        "flipped_faces", obj["name"], "consistent outward face winding", detail,
        fixable=fix_safe, detail=detail, impact=impact, remedy=remedy,
    )
    rules.found[-1]["facts"].update({
        "flipped_faces": int(winding.get("flipped_faces", 0)),
        "inward_shells": int(winding.get("inward_shells", 0)),
        "inward_faces": int(winding.get("inward_faces", 0)),
        "non_orientable": bool(winding.get("non_orientable", False)),
        "fix_safe": fix_safe,
        "fix_blocker": blocker,
        "double_sided": bool(winding.get("double_sided", False)),
        "negative_scale": bool(winding.get("negative_scale", False)),
    })
