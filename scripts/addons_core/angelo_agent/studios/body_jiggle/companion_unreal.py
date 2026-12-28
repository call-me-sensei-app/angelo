# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unreal Engine 5 AnimDynamics & KawaiiPhysics experimental companion exporter (NO_NUMPY_OK)."""

import json


def build_unreal_jiggle_manifest(asset_name, chains, *, export_mode="RUNTIME"):
    """Build experimental Unreal 5 AnimDynamics + KawaiiPhysics manifest (JSON)."""
    return {
        "schema_version": "1.0",
        "experimental": True,
        "status_note": (
            "Experimental companion export: Unreal Engine has no stock Python API for authoring AnimGraph nodes; "
            "use the AnimDynamics node snippet or KawaiiPhysics parameter table inside your AnimBP."
        ),
        "generator": "Angelo v4.0.0 Body Jiggle Studio",
        "target_engine": "Unreal Engine 5.4+",
        "asset_name": str(asset_name),
        "export_mode": str(export_mode).upper(),
        "chains": [
            {
                "name": ch["name"],
                "region": ch["region"],
                "bone_name": ch["bone_name"],
                "parent_bone": ch["parent_bone"],
                "kawaii_physics": dict(ch["unreal"]["kawaii_physics"]),
                "anim_dynamics": dict(ch["unreal"]["anim_dynamics"]),
            }
            for ch in chains
        ],
    }


def generate_unreal_anim_dynamics_snippet(manifest):
    """Generate pasteable Unreal AnimGraph AnimDynamics node text + KawaiiPhysics reference table."""
    lines = [
        "// Angelo v4.0.0 Body Jiggle Studio — EXPERIMENTAL Unreal Engine 5 AnimBP Companion",
        "// Note: Paste AnimDynamics node blocks into an AnimGraph, or enter the KawaiiPhysics table values.",
        "",
    ]
    for idx, ch in enumerate(manifest.get("chains", ())):
        ad = ch["anim_dynamics"]
        bname = ch["bone_name"]
        box = ad["BoxExtentCm"]
        lines.extend([
            f"// --- Region {ch['region']} ({bname}) ---",
            f'Begin Object Class=/Script/AnimGraph.AnimGraphNode_AnimDynamics Name="AnimGraphNode_AnimDynamics_{idx}"',
            f'   Node=(BoundBone=(BoneName="{bname}"),bLinearSpring=True,bAngularSpring=True,'
            f'LinearSpringConstant={ad["LinearSpringConstant"]},'
            f'AngularSpringConstant={ad["AngularSpringConstant"]},'
            f'bOverrideLinearDamping=True,LinearDampingOverride={ad["LinearDamping"]},'
            f'bOverrideAngularDamping=True,AngularDampingOverride={ad["AngularDamping"]},'
            f'GravityScale={ad["GravityScale"]},'
            f'BoxExtents=(X={box[0]},Y={box[1]},Z={box[2]}),'
            f'ConstraintSetup=(AngularConstraintType=Angular,AngularLimitsMin=(X=-{ad["AngularLimitDeg"]},Y=-{ad["AngularLimitDeg"]},Z=-{ad["AngularLimitDeg"]}),'
            f'AngularLimitsMax=(X={ad["AngularLimitDeg"]},Y={ad["AngularLimitDeg"]},Z={ad["AngularLimitDeg"]})))',
            f'   NodePosX={idx * 320}',
            "   NodePosY=0",
            "End Object",
            "",
        ])

    lines.extend([
        "// === KawaiiPhysics Parameter Table (if using KawaiiPhysics plugin) ===",
        "// " + json.dumps(
            [
                {"region": ch["region"], "RootBone": ch["bone_name"], **ch["kawaii_physics"]}
                for ch in manifest.get("chains", ())
            ],
            indent=2,
        ).replace("\n", "\n// "),
        "",
    ])
    return "\n".join(lines)
