# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib schema & constants for Angelo v4.0.0 Animated Mesh-to-3DGS & Triangle-Bound Splat Studio (NO_NUMPY_OK)."""

from ...action_schema_types import ALIAS, boolean, enum, integer, nullable, number, obj, stated, text

GSPLAT_RIG_OPS = (
    "INSPECT",
    "MESH_TO_ANIMATED_SPLATS",
    "BIND_CAPTURED_SPLATS",
    "UPDATE_RIG_PARAMS",
    "DENSITY_HEATMAP",
    "OPTIMIZE_SPLATS",
    "BAKE_4DGS_SEQUENCE",
    "UNBIND_RIG",
    "REMOVE",
)

SAMPLING_MODES = ("ADAPTIVE", "UNIFORM", "CURVATURE_ONLY", "TEXTURE_ONLY")
DEFORM_SCALE_MODES = ("ANISOTROPIC", "ISOTROPIC", "RIGID")
EXPORT_4DGS_FORMATS = ("SPZ_V2", "PLY")

RIG_MODIFIER_NAME = "ANGELO_GSPLAT_RIG"
RIG_NODE_GROUP_PREFIX = "Angelo_GSplat_TriangleRig"
HEATMAP_MATERIAL_SUFFIX = "_DensityHeatmap"
MAX_4DGS_FRAMES = 2000


def clean_obj_name(raw, fallback="Angelo_Anim3DGS", max_len=60):
    """Sanitize a Blender object name without altering valid names like ``Cube.001_Anim3DGS``."""
    text = "".join(ch for ch in str(raw or "") if ch >= " " and ch != "\x7f").strip()
    if not text:
        text = str(fallback or "Angelo_Anim3DGS")
    return text[:max_len]

# Canonical per-point binding attribute names shared by sampler_math, gn_rig_builder, and ops.
ATTR_V0 = "gs_v0"
ATTR_V1 = "gs_v1"
ATTR_V2 = "gs_v2"
ATTR_BARY = "gs_bary"
ATTR_LOCAL_OFFSET = "gs_local_offset"
ATTR_LOCAL_ROT = "gs_local_rot"
ATTR_REST_SCALE = "gs_rest_scale"
ATTR_REST_METRIC = "gs_rest_metric"
ATTR_LOCAL_NORMAL = "gs_local_normal"
ATTR_REST_TRI_ROT_INV = "gs_rest_tri_rot_inv"
ATTR_REST_RAD_BASE = "gs_rest_rad_base"
ATTR_DENSITY_HEAT = "gs_density_heat"
ATTR_BOUND_MASK = "gs_bound_mask"
ATTR_REST_SH0 = "gs_rest_sh0"
ATTR_REST_SH1 = "gs_rest_sh1"
ATTR_REST_SH2 = "gs_rest_sh2"

# Per-operation defaults are applied inside ops.py so partial updates (UPDATE_RIG_PARAMS)
# and multi-mode ops (OPTIMIZE_SPLATS, BIND_CAPTURED_SPLATS) never clobber omitted fields.
GSPLAT_RIG_SCHEMA = stated(obj({
    "operation": enum(GSPLAT_RIG_OPS, "INSPECT"),
    "target_object": nullable(text(128)),
    "source_mesh": nullable(text(128)),
    "splat_name": nullable(text(64)),
    "alias": ALIAS,
    "target_splats": integer(64, 1_000_000, 35000),
    "sampling_mode": enum(SAMPLING_MODES, "ADAPTIVE"),
    "texture_detail_weight": number(0.0, 10.0, 3.0),
    "curvature_weight": number(0.0, 10.0, 2.0),
    "boundary_weight": number(0.0, 10.0, 2.5),
    "silhouette_sharpness": number(0.0, 1.0, 0.75),
    "flatness": number(0.02, 1.0, 0.12),
    "overlap_factor": number(0.6, 3.0, 1.35),
    "opacity": number(0.05, 1.0, 0.96),
    "use_uv_textures": boolean(True),
    "use_evaluated_mesh": boolean(True),
    "seed": integer(0, 1_000_000, 42),
    "attach_rig": boolean(True),
    "deform_scale_mode": enum(DEFORM_SCALE_MODES, "ANISOTROPIC"),
    "min_stretch": number(0.1, 1.0, 0.45),
    "max_stretch": number(1.0, 5.0, 2.2),
    "splat_scale_mult": number(0.1, 4.0, 1.0),
    "opacity_mult": number(0.05, 2.0, 1.0),
    "rotate_sh_l1": boolean(True),
    "max_bind_distance": nullable(number(0.001, 100.0)),
    "prune_unbound": boolean(False),
    "relight": boolean(True),
    "relight_strength": number(0.0, 1.0, 0.75),
    "roughness": number(0.0, 1.0, 0.55),
    "metallic": number(0.0, 1.0, 0.0),
    "density_heatmap": boolean(False),
    "enabled": nullable(boolean(True)),
    "keep_ratio": nullable(number(0.05, 0.98)),
    "reduction_ratio": nullable(number(0.05, 0.98)),
    "preserve_detail_weight": number(0.0, 1.0, 0.85),
    "min_opacity": number(0.0, 0.9, 0.03),
    "dilate_survivors": boolean(True),
    "in_place": boolean(False),
    "hide_source": boolean(False),
    "output_dir": nullable(text(512)),
    "export_format": enum(EXPORT_4DGS_FORMATS, "SPZ_V2"),
    "frame_start": integer(0, 100000, 1),
    "frame_end": integer(0, 100000, 24),
    "frame_step": integer(1, 100, 1),
    "file_prefix": nullable(text(64)),
    "overwrite": boolean(False),
    "bake_current_pose": boolean(True),
}, required=("operation",)), keep=("operation",))

GSPLAT_RIG_SCHEMAS = {"gsplat_rig_ops": GSPLAT_RIG_SCHEMA}
GSPLAT_RIG_SCENE_KINDS = frozenset({"gsplat_rig_ops"})
GSPLAT_RIG_GEOMETRY_KEEPS = ("gsplat_rig_ops",)
GSPLAT_RIG_MUTATIONS = {"gsplat_rig_ops": ("creates", "object", "pointcloud", "modifier", "material")}

GSPLAT_RIG_NOTES = {
    "gsplat_rig_ops": (
        "Animated Mesh-to-3DGS & Triangle-Bound Gaussian Splat Studio (cross-platform Blender 5.3 native "
        "PointCloudType::GSplat + compiled C++ Geometry Nodes rig, zero Python per-frame handlers). "
        "MESH_TO_ANIMATED_SPLATS converts any static or rigged/deforming mesh into clean-silhouette, UV-textured "
        "3D Gaussian Splats with adaptive detail/curvature/boundary density clustering, silhouette edge clamping, "
        "live triangle-bound deformation (Armatures, Shape Keys, Cloth, GNM Head expressions), and PGSR relighting. "
        "BIND_CAPTURED_SPLATS binds imported 3DGS captures (.ply/.spz) onto any proxy or rigged mesh with exact "
        "scale-invariant barycentric anchoring, bound-distance masking, local-axis elbow-bend stretch clamping, and "
        "real-time Wigner-D L1 SH rotation. Also supports partial UPDATE_RIG_PARAMS, DENSITY_HEATMAP visualization, "
        "detail-preserving OPTIMIZE_SPLATS thinning (keep_ratio / reduction_ratio / target_splats), "
        "BAKE_4DGS_SEQUENCE (Blender-compatible RUB SPZ v2 / .ply + manifest), UNBIND_RIG, INSPECT, and REMOVE."
    ),
}
