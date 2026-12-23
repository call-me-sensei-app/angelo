# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared strand contract and mutation policy for Angelo v3.3.0 hair tools (stdlib-only, NO_NUMPY_OK).

Every v3.3.0 hair subsystem (strip UV rectifier, topology optimizer, rhythm pass, texture studio,
physics auto-rig, head refit, customization shape keys, and VRChat preflight) consumes the same
``Strand`` and ``StrandAnalysis`` structures so strand identity, root/tip direction, region,
and confidence stay consistent across the entire pipeline—including on imported irregular meshes.
"""

from dataclasses import dataclass

STRAND_TOPOLOGIES = (
    "OPEN_STRIP",
    "CLOSED_TUBE",
    "THICK_STRIP",
    "TRI_TIP",
    "BRANCHED",
    "UNRESOLVED",
)

HAIR_REGIONS = (
    "bangs",
    "side_l",
    "side_r",
    "back",
    "twintail_l",
    "twintail_r",
    "crown",
    "accessory",
    "unknown",
)

TIP_KINDS = ("APEX", "OPEN_EDGE", "CLOSED_CAP", "UNRESOLVED")

# Explicit root-to-tip convention shared with Angelo's existing Hair Texture atlas (V=0 root, V=1 tip).
ROOT_V = 0.0
TIP_V = 1.0

# Custom property keys persisted on authored or analyzed hair meshes.
STRAND_META_PROP = "angelo_hair_strands_v1"
STRAND_ROOT_ATTR = "angelo_hair_root"
STRAND_ID_ATTR = "angelo_hair_strand_id"
STRAND_REGION_ATTR = "angelo_hair_region"

# Quantitative safety caps (prevent pathological O(N^2) stalls on dense accidental selections).
MAX_ANALYZE_VERTS = 250_000
MAX_ANALYZE_FACES = 250_000
MAX_STRANDS_ANALYZED = 2048


@dataclass(frozen=True)
class Strand:
    """Canonical representation of one hair strand extracted from any mesh."""

    strand_id: str
    topology: str
    rings: tuple                  # tuple[tuple[int, ...], ...] ordered vertex indices root -> tip
    face_indices: tuple           # tuple[int, ...] mesh polygon indices belonging to this strand
    corner_charts: tuple          # tuple[tuple[int, ...], ...] face loop-corner tuples for UV ops
    centerline: tuple             # tuple[tuple[float, float, float], ...] world/local ring centers
    arc_lengths: tuple            # tuple[float, ...] cumulative arc length per ring (0.0 at root)
    root_frame: tuple             # (tangent, outward_normal, binormal) unit 3-vectors at root
    frames: tuple                 # tuple[(T, N, B), ...] parallel-transported frame per ring
    tip_kind: str                 # APEX | OPEN_EDGE | CLOSED_CAP | UNRESOLVED
    tip_vertex: int               # vertex index of collapsed apex when tip_kind == "APEX", else -1
    region: str                   # semantic region in HAIR_REGIONS
    confidence: float             # [0.0, 1.0] topological classification confidence
    protected_rings: tuple        # tuple[int, ...] ring indices locked against removal (roots/tips)
    width_profile: tuple          # tuple[float, ...] cross-section width per ring (meters)
    thickness_profile: tuple      # tuple[float, ...] cross-section thickness per ring (meters)
    vertex_indices: tuple         # tuple[int, ...] sorted unique vertex indices of this strand

    @property
    def length(self):
        return float(self.arc_lengths[-1]) if self.arc_lengths else 0.0

    @property
    def mean_width(self):
        return (sum(self.width_profile) / len(self.width_profile)) if self.width_profile else 0.0

    @property
    def max_width(self):
        return max(self.width_profile) if self.width_profile else 0.0

    def to_summary(self):
        return {
            "strand_id": self.strand_id,
            "topology": self.topology,
            "region": self.region,
            "tip_kind": self.tip_kind,
            "rings": len(self.rings),
            "faces": len(self.face_indices),
            "verts": len(self.vertex_indices),
            "length": round(self.length, 5),
            "mean_width": round(self.mean_width, 5),
            "confidence": round(float(self.confidence), 3),
        }


@dataclass(frozen=True)
class StrandAnalysis:
    """Complete hair mesh strand breakdown returned by ``hair_strand_math.analyze_hair_mesh``."""

    strands: tuple                # tuple[Strand, ...]
    unresolved_faces: tuple       # tuple[int, ...] faces that could not be assigned cleanly
    head_center: tuple            # (x, y, z) inferred or provided head center
    head_radii: tuple             # (rx, ry, rz) inferred or provided head radii
    vert_count: int
    face_count: int
    warnings: tuple = ()

    @property
    def resolved_count(self):
        return sum(1 for s in self.strands if s.topology != "UNRESOLVED")

    @property
    def unresolved_count(self):
        return sum(1 for s in self.strands if s.topology == "UNRESOLVED")

    def by_region(self):
        groups = {}
        for s in self.strands:
            groups.setdefault(s.region, []).append(s)
        return groups

    def to_receipt(self):
        region_counts = {}
        topo_counts = {}
        for s in self.strands:
            region_counts[s.region] = region_counts.get(s.region, 0) + 1
            topo_counts[s.topology] = topo_counts.get(s.topology, 0) + 1
        return {
            "strand_count": len(self.strands),
            "resolved_count": self.resolved_count,
            "unresolved_count": self.unresolved_count,
            "unresolved_faces": len(self.unresolved_faces),
            "vert_count": self.vert_count,
            "face_count": self.face_count,
            "regions": region_counts,
            "topologies": topo_counts,
            "head_center": [round(float(c), 5) for c in self.head_center],
            "head_radii": [round(float(r), 5) for r in self.head_radii],
            "warnings": list(self.warnings),
            "strands": [s.to_summary() for s in self.strands[:64]],
        }


@dataclass(frozen=True)
class MutationPolicy:
    """Shared safety contract checked before any v3.3.0 hair operation mutates Blender data."""

    operation: str
    changes_topology: bool = False
    modifies_uvs: bool = False
    modifies_materials: bool = False
    modifies_weights: bool = False
    modifies_shapekeys: bool = False
    forbid_shapekeys_in_place: bool = False
    require_single_user_mesh: bool = True
    require_single_user_material: bool = False
    allow_armature_target: bool = False


POLICY_OPTIMIZE = MutationPolicy(
    operation="hair_optimize_strands",
    changes_topology=True,
    forbid_shapekeys_in_place=True,
    require_single_user_mesh=True,
)
POLICY_STRIP_UV = MutationPolicy(
    operation="hair_strip_uv",
    modifies_uvs=True,
    require_single_user_mesh=True,
)
POLICY_RHYTHM = MutationPolicy(
    operation="hair_rhythm_vary",
    require_single_user_mesh=True,
)
POLICY_TEXTURE_V2 = MutationPolicy(
    operation="hair_texture_studio",
    modifies_materials=True,
    require_single_user_mesh=False,
    require_single_user_material=True,
)
POLICY_AUTO_RIG = MutationPolicy(
    operation="hair_physics_rig",
    modifies_weights=True,
    require_single_user_mesh=True,
    allow_armature_target=True,
)
POLICY_REFIT = MutationPolicy(
    operation="hair_refit_avatar",
    modifies_shapekeys=True,
    require_single_user_mesh=True,
)
POLICY_CUSTOM_KEYS = MutationPolicy(
    operation="hair_custom_shapekeys",
    modifies_shapekeys=True,
    require_single_user_mesh=True,
)
