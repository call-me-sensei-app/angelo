#ifndef MESH_TO_GROOM_INTERNAL_HPP
#define MESH_TO_GROOM_INTERNAL_HPP

#include "mesh_to_groom_c_api.h"
#if !defined(__EMSCRIPTEN__) || defined(MTG_BUILD_CARDS_V2)
#include "any_hair_cards_c_api.h"
#endif

#include <array>
#include <bit>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <vector>

// Shared by the native solver TUs. Build them with one C++20 toolset and CRT.
// Only the fixed C views in mesh_to_groom_c_api.h cross the DLL boundary.
#pragma pack(push, 8)
namespace mtg {

class GpuSurfaceAccel;

struct GpuAccelStats {
    bool active{};
    std::string backend;
    std::string adapter_name;
    std::string fallback_reason;
    double upload_ms{};
    double dispatch_ms{};
    double fit_pass1_ms{};
    double silhouettes_ms{};
    double reseat_pack_ms{};
    double root_streams_ms{};
    double root_refill_ms{};
    std::uint64_t queries{};
    std::uint32_t dispatches{};
    std::uint32_t fit_pass1_dispatches{};
    std::uint32_t silhouettes_dispatches{};
    std::uint32_t reseat_pack_dispatches{};
    double settle_launches_ms{};
    std::uint32_t settle_launches_dispatches{};
    std::uint32_t root_streams_dispatches{};
    std::uint32_t root_refill_dispatches{};
};

using VertexId = std::int32_t;
using FaceId = std::int32_t;
using HalfEdgeId = std::int32_t;
using ComponentId = std::int32_t;
using FeatureId = std::int32_t;
using CurveId = std::int32_t;
using LockId = std::int32_t; // Groom guide/motion domain.
using StructuralLockId = std::int32_t; // Stage 2 representative domain.
using ScalpFaceId = std::int32_t; // Distinct index domain from FaceId.
inline constexpr std::int32_t invalid_id = MTG_INVALID_ID;
inline constexpr float no_parent_u = -1.0f;

struct Vec2f { float x{}, y{}; };
struct Vec3f { float x{}, y{}, z{}; };
struct Vec3d { double x{}, y{}, z{}; };
using Triangle = std::array<VertexId, 3>;
using LinearRgb = std::array<float, 3>;

// Parallel transport between unit tangents, with reprojection at a half turn.
[[nodiscard]] Vec3f transport_section(Vec3f vector, Vec3f from, Vec3f to);

struct Aabb {
    Vec3f min;
    Vec3f max;
};

struct CanonicalFrame {
    Vec3d origin_world;
    double world_units_per_canonical_unit{1.0};
    double meters_per_world_unit{1.0};
    MtgFrontAxis front_axis{MTG_FRONT_POS_X}; // Resolved before using the frame.
    float front_confidence{1.0f};
    double groom_meters_per_canonical_unit{1.0};

    [[nodiscard]] constexpr Vec3f canonical_direction(Vec3f v) const noexcept {
        switch (front_axis) {
            case MTG_FRONT_POS_Y: return {v.y, -v.x, v.z};
            case MTG_FRONT_NEG_X: return {-v.x, -v.y, v.z};
            case MTG_FRONT_NEG_Y: return {-v.y, v.x, v.z};
            default: return v;
        }
    }

    [[nodiscard]] constexpr Vec3f world_direction(Vec3f v) const noexcept {
        switch (front_axis) {
            case MTG_FRONT_POS_Y: return {-v.y, v.x, v.z};
            case MTG_FRONT_NEG_X: return {-v.x, -v.y, v.z};
            case MTG_FRONT_NEG_Y: return {v.y, -v.x, v.z};
            default: return v;
        }
    }

    [[nodiscard]] constexpr Vec3f canonical_position(Vec3f p) const noexcept {
        const double s = world_units_per_canonical_unit;
        return canonical_direction({static_cast<float>((p.x - origin_world.x) / s),
                                    static_cast<float>((p.y - origin_world.y) / s),
                                    static_cast<float>((p.z - origin_world.z) / s)});
    }

    [[nodiscard]] constexpr Vec3f world_position(Vec3f p) const noexcept {
        const Vec3f v = world_direction(p);
        const double s = world_units_per_canonical_unit;
        return {static_cast<float>(origin_world.x + s * v.x),
                static_cast<float>(origin_world.y + s * v.y),
                static_cast<float>(origin_world.z + s * v.z)};
    }

    [[nodiscard]] constexpr float world_length(float canonical) const noexcept {
        return static_cast<float>(canonical * world_units_per_canonical_unit);
    }

    [[nodiscard]] constexpr float canonical_mm(double mm) const noexcept {
        return static_cast<float>(0.001 * mm / groom_meters_per_canonical_unit);
    }

    // Scalp seating and the visible crease follow scene geometry, even when
    // the optically calibrated fiber gauge uses a normalized groom scale.
    [[nodiscard]] constexpr float scene_mm(double mm) const noexcept {
        return static_cast<float>(0.001 * mm / (world_units_per_canonical_unit * meters_per_world_unit));
    }

    [[nodiscard]] constexpr double millimeters(float canonical) const noexcept {
        return 1000.0 * canonical * groom_meters_per_canonical_unit;
    }
};

static_assert(CanonicalFrame{{}, 2.0, 1.0, MTG_FRONT_POS_Y}.canonical_position({0, 2, 0}).x == 1);
static_assert(CanonicalFrame{{}, 2.0, 1.0, MTG_FRONT_POS_Y}.world_position({0, 1, 0}).x == -2);
static_assert(CanonicalFrame{{}, 2.0, 1.0, MTG_FRONT_NEG_Y}.canonical_position({0, -2, 0}).x == 1);
static_assert(CanonicalFrame{{}, 2.0, 1.0, MTG_FRONT_NEG_X}.canonical_position({-2, 0, 0}).x == 1);

// c_api.cpp validates counts, index bounds and config ranges before dispatch.
// Borrowed spans and texture pointers live only for a solve.
// Use scalar loads, since caller buffers contain floats/indices, not Vec3f or Triangle objects.
struct MeshView {
    std::span<const float> world_positions_xyz;
    std::span<const std::int32_t> triangle_indices;
    std::span<const float> triangle_uv;
    std::span<const float> normal_triangle_uv;
    std::span<const float> colors_rgba;
    std::span<const MtgMaterialView> materials;
    std::span<const std::int32_t> triangle_material_slot;
    MtgColorDomain color_domain{MTG_COLOR_NONE};
};

struct ExplicitScalpInput {
    std::span<const float> world_positions_xyz;
    std::span<const std::int32_t> triangle_indices;
    std::span<const float> triangle_uv;
    std::span<const std::uint8_t> face_mask;
    bool flip_normals{};
};

struct SolveOptions {
    MtgFrontAxis front_axis{MTG_FRONT_AUTO};
    MtgPartingMode parting_mode{MTG_PART_AUTO};
    MtgFlowPrecision flow_precision{MTG_FLOW_AUTO};
    std::uint32_t seed{519201};
    std::uint32_t strand_count{};
    std::uint32_t points_per_curve{32};
    std::uint32_t max_macro_locks{MTG_MAX_MACRO_LOCKS}; // Hard cap, even in adaptive mode.
    std::uint32_t thread_count{};
    double meters_per_world_unit{1.0};
    float root_radius_mm{0.108f};
    float tip_radius_mm{0.028f};
    float volume_loft{1.0f};
    float scalp_inset_ratio{0.022f};
    float head_clearance_mm{1.5f};
    float depth_step_mm{2.5f};
    bool allow_strips{}; // Automatic groom and its Cards v1 consumers, never authored scalp.
    LinearRgb fallback_color{0.0033f, 0.0024f, 0.0027f};

    [[nodiscard]] std::uint32_t render_budget() const noexcept {
        return strand_count ? strand_count : 64000u;
    }
};

class SolveError final : public std::runtime_error {
public:
    SolveError(MtgStatus status, const char* message) : std::runtime_error(message), status_(status) {}
    [[nodiscard]] MtgStatus status() const noexcept { return status_; }

private:
    MtgStatus status_;
};

// Native input topology in canonical units. Face and corner order are preserved
// across analysis and tracing. BVHs index original faces. Geometric welding is
// for connectivity only (via welded_vertex), leaving UV seams and colors intact.
struct CanonicalMesh {
    std::vector<Vec3f> vertices;
    std::vector<Triangle> triangles;
};

struct SurfaceRef {
    FaceId face{invalid_id};
    Vec3f barycentric;
};

struct SurfaceHit {
    SurfaceRef ref;
    Vec3f position;
    Vec3f normal; // Unit geometric normal, canonical. This is never NormalGL.
    float distance{}; // Nonnegative canonical length along the ray or to the query.
};

struct BvhNode {
    Aabb bounds;
    std::uint32_t first{}; // Leaf: first primitive. Internal: left child, right = first + 1.
    std::uint32_t count{}; // Zero for an internal node.
};

struct BvhTri {
    Vec3f v0;
    FaceId face{};
    Vec3f e1;
    Vec3f e2;
    float n2{};
};

struct alignas(16) Bvh4Node {
    float min_x[4], min_y[4], min_z[4];
    float max_x[4], max_y[4], max_z[4];
    std::uint32_t child[4]; // Leaf: first primitive slot. Internal: child Bvh4Node index. Empty: ~0u.
    std::uint32_t count[4]; // >0: leaf primitive count. 0: internal (or empty when child == ~0u).
};

struct TriangleBvh {
    std::vector<BvhNode> nodes; // Empty or rooted at node 0.
    std::vector<FaceId> primitives;
    std::vector<BvhTri> leaf_tris; // Cache-local triangle geometry parallel to primitives.
    std::vector<Bvh4Node> nodes4;  // 4-wide SoA BVH collapsed from binary nodes for SIMD traversal.
    Aabb root_bounds{};
};

// Exactly one face classification. Secondary appearance eligibility lives in
// the cavity profile and point attributes, independent of topology exclusion.
enum class FaceClass : std::uint8_t { exterior, degenerate, cavity, mannequin, neck_plug, accessory };

struct FaceInfo {
    Vec3f normal;
    float twice_area{};
    ComponentId component{invalid_id};
    FaceClass classification{FaceClass::degenerate};
    std::uint8_t reserved[3]{};
};

struct ManifoldTopology {
    std::vector<VertexId> welded_vertex; // Idempotent representative of each input vertex.
    // Slot 3*f+k is the edge opposite corner k, directed k+1 -> k+2 mod 3.
    // Pair only reversed incidences with exactly two nondegenerate incident
    // faces, both exterior. Cut boundaries, non-manifold and same-wound edges.
    // A valid twin is reciprocal and identifies BOTH the next face and edge.
    std::vector<HalfEdgeId> twin;
};

struct SurfaceSample {
    Vec3f position;
    Vec3f normal;
    SurfaceRef ref;
};

struct KdNode {
    std::uint32_t sample{};
    std::int32_t left{invalid_id};
    std::int32_t right{invalid_id};
    std::uint32_t axis{};
};

struct SurfaceCloud {
    std::vector<SurfaceSample> samples; // Bounded exterior samples, including thin feature support.
    std::vector<KdNode> nodes;           // Empty or rooted at 0, split at samples[node.sample].
};

struct SurfaceFilter {
    Vec3f normal;            // Unit expected normal if min_normal_dot > -1.
    float min_normal_dot{-1.0f}; // -1 disables normal gating.
    ComponentId component{invalid_id};
    FeatureId feature{invalid_id};
    std::span<const FeatureId> feature_by_face{}; // Required when feature is set.
};

struct PlaneSupport {
    SurfaceRef ref; // Closest compatible sample's native provenance.
    Vec3f foot;
    Vec3f normal;
    float signed_gap{}; // dot(query - foot, normal), in canonical units.
    float confidence{}; // 0 means unsupported.
};

struct ScalpPin {
    ScalpFaceId triangle{invalid_id};
    Vec3f barycentric;
    Vec2f uv{-1.0f, -1.0f};
};

struct ScalpFaceBinding {
    FaceId original_triangle{invalid_id};
    std::array<std::uint8_t, 3> original_corners{0, 1, 2}; // Chart corner -> input corner.
    std::uint8_t boundary_edges{}; // Bit k marks the edge opposite chart corner k.
    ComponentId island{invalid_id};
    std::uint8_t boundary_vertices{}; // Bit k marks chart corner k on the patch rim.
};

struct ScalpSurface {
    CanonicalMesh mesh;
    std::vector<Vec2f> vertex_uv; // Chart vertex order. Explicit UVs are authored.
    std::vector<Vec3f> vertex_normals;
    TriangleBvh bvh;
    bool is_explicit{};
    bool is_subset{}; // A face mask was supplied, even if all faces were selected.
    bool flip_requested{};
    std::uint32_t flipped_faces{};
    std::uint32_t island_count{};
    std::vector<Vec3f> world_vertices; // Original float32 world positions, in chart vertex order.
    std::vector<ScalpFaceBinding> face_binding; // Indexed by the emitted chart triangle.
};

struct ExplicitScalpProjection {
    ScalpPin pin;
    Vec3f position;
    Vec3f normal; // Oriented geometric face normal, including any explicit flip.
    float distance{};
    float signed_side{}; // Local plane-side test only, never a solid distance.
};

struct ScalpProjectionFilter {
    ComponentId island{invalid_id};
    Vec3f normal_hint; // Unit direction when min_normal_dot > -1.
    float min_normal_dot{-1.f};
    float backface_tolerance{}; // Canonical length. Set to infinity to allow either side.
    bool reject_rim{true};
};

struct MeshBarrier {
    CanonicalMesh mesh;
    TriangleBvh bvh;
    bool closed_oriented{};
    // Open heads with a fitted scalp only. Bits use topology's opposite-corner slots.
    std::vector<std::uint8_t> crown_rim_edges;
};

struct NeckFit {
    Vec2f center_xy;
    Vec2f top_radii_xy;
    Vec2f bottom_radii_xy;
    float z_bottom{};
    float z_top{};
};

struct CranialFit {
    Vec3f head_center;
    Vec3f head_radii; // Ellipsoidal core fit, canonical.
    Vec3f crown_center;
    float skull_radius{};
    std::optional<NeckFit> neck;
};

struct RimKnot {
    float y{}, z{}, x{}; // Measured 3D bang lip; y is strictly increasing within a run.
};

struct IndexRange {
    std::uint32_t first{};
    std::uint32_t count{};
};

struct BangRim {
    std::vector<RimKnot> knots;
    // Each run is supported on one sheet. Do not fit PCHIP across gaps or depth breaks.
    std::vector<IndexRange> runs;
};

struct CurtainSlice {
    float z{};
    float y_min{}, y_max{}; // Continuous rear curtain, stopped at separate lobes/air gaps.
};

struct CavityProfile {
    float z_min{}, z_max{};
    float forehead_x{};
    float aperture_x{}; // Depth of the outer fringe cut, from the measured forehead crest.
    float brow_hem_z{};
    std::vector<CurtainSlice> posterior_curtain; // Z-ordered; empty if no curtain was found.
};

struct CrownPartKnot {
    float x{}, y{}, z{}; // Fore/aft station, transverse groove offset, outer roof height.
};

struct PartingProfile {
    MtgPartingMode mode{MTG_PART_CENTER};
    Vec2f whorl_center;
    float offset_y{}, slope{};
    std::vector<CrownPartKnot> knots; // Increasing X, including interpolated short occlusions.

    [[nodiscard]] bool split() const noexcept { return mode != MTG_PART_WHORL && knots.size() >= 2; }
    [[nodiscard]] CrownPartKnot at(float x) const noexcept;
    [[nodiscard]] float distance(Vec3f p) const noexcept { return p.y - at(p.x).y; }
};

// Original (pre-weld) strip charts. Coordinates are transverse/longitudinal;
// material UVs remain in MeshView, including the original corner order.
struct StripFacet {
    FaceId face;
    std::array<Vec2f, 3> uv;
};
struct HairStrip {
    std::vector<StripFacet> facets;
    const MtgTextureView* mask{}; // Borrowed for the synchronous solve.
    float area{}, left{}, right{}, peak_alpha{1.f};
    Vec3f ends[2]{};
};

struct SourceAnalysis {
    CanonicalFrame frame;
    CanonicalMesh mesh;
    std::vector<FaceInfo> faces; // Exactly mesh.triangles.size().
    ManifoldTopology topology;
    std::vector<HairStrip> strips;
    TriangleBvh exterior_bvh;
    TriangleBvh cavity_barrier_bvh; // Open, peeled input sheets; use for intersection tests.
    SurfaceCloud exterior_cloud;
    std::optional<MeshBarrier> explicit_head;
    CranialFit cranial;
    CavityProfile cavity;
    PartingProfile parting;
    BangRim bang_rim;
    ScalpSurface scalp;
    float source_crown_roof_z{}; // Source envelope reference, independent of the authored scalp height.

    // fit_scalp seats on a closed head only. An open bust is a barrier, not a binding surface.
    [[nodiscard]] bool source_fitted_bed() const noexcept {
        return !scalp.is_explicit && (!explicit_head || !explicit_head->closed_oriented);
    }
};

enum class FeatureKind : std::uint8_t {
    sheet, bang, cheek_petal, decorative_curl, drill, braid_lobe, thin_wisp, ahoge, posterior, updo_coil
};

struct FaceFlow {
    Vec3f tangent_axis; // Unoriented, unit and tangent when usable. Zero on excluded faces.
    float coherence{};  // Confidence in tangent_axis, [0,1].
    std::uint8_t cut_edges{}; // Bits 0-2 use opposite-corner slots; cuts are reciprocal.
    std::uint8_t reserved[3]{};
};

struct FeatureRegion {
    FeatureKind kind{FeatureKind::sheet};
    std::uint8_t reserved[3]{};
    ComponentId component{invalid_id};
    FaceId representative{invalid_id};
    Aabb bounds;
};

enum class SeedKind : std::uint8_t { crown, lip, tip, feature };

struct RouteSeed {
    SurfaceRef surface;
    SeedKind kind{SeedKind::crown};
    std::uint8_t reserved[3]{};
};

struct RouteLink {
    // Explicit nonlocal link at a measured join/tie. Require 3D clearance and
    // a supported continuation at both ends before admitting one to the graph.
    SurfaceRef a;
    SurfaceRef b;
    float cost{}; // Positive canonical length cost.
};

enum class BraidSectionLinkKind : std::uint8_t { manifold_axis, aligned_axis, counter_winding_pair };
enum BraidLobeEvidence : std::uint8_t { braid_counter_winding = 1u << 0, braid_radial_peak = 1u << 1 };

struct BraidAxisSection {
    Vec3f center; // Area-weighted center of the observed band.
    Aabb bounds;
    FaceId anchor;
    std::int32_t band;
    std::uint8_t lobe_evidence;
};

struct BraidSectionLink {
    std::uint32_t from, to; // Proximal-first for axial links.
    BraidSectionLinkKind kind;
};

struct BraidGraph {
    // Ordered from higher to lower sections. Links carry observed evidence;
    // counter-winding pairs are correspondences, not inter-piece joins.
    std::vector<BraidAxisSection> sections;
    std::vector<BraidSectionLink> links;
    std::vector<std::int32_t> section_by_face; // Absent when no braid evidence was retained.
};

struct NeuralFlowUsage {
    std::uint32_t faces_used{};
    std::uint32_t cut_edges_overridden{}; // Unique welded twin pairs with a valid prediction.
};

// Read a validated directed prediction, normalized after tangent projection.
[[nodiscard]] Vec3f neural_tangent(const MtgNeuralFlowPriorV1&, std::size_t face, Vec3f normal) noexcept;

struct TailTie {
    Vec3f center{}; // Measured compact neck center relative to the cranial center.
    Vec3f axis{};   // Outward exit axis from the cranial center.
    float radius{}; // Robust neck radius in canonical units.
};

struct FlowAndFeatures {
    std::vector<FaceFlow> flow;             // Native face domain, including excluded rows.
    std::vector<FeatureId> feature_by_face; // Dense feature IDs or -1 for excluded faces.
    std::vector<FeatureRegion> features;
    std::vector<RouteSeed> seeds;
    std::vector<RouteLink> links;
    // Whole raised components use their component ID. A crest welded into a
    // larger cap has its own region restricted to the projecting appendage.
    std::vector<FaceId> raised_stems;
    std::vector<std::int32_t> raised_region_by_face;
    Vec3f updo_gather{};
    Vec3f updo_center{};
    float updo_coil_reach{};
    bool has_updo_bun{};
    std::vector<TailTie> tail_ties; // Geometry-driven single/multi ponytail throats.
    std::vector<FaceId> tail_cap; // Welded dome, excluding detached fringe, ribbons and ties.
    bool retain_braid_graph{}; // Card analysis: retain local IDs even when the graph is empty.
    BraidGraph braids;
    // Logical plaits can span many cut features and manifold components.
    std::vector<FaceId> plait_by_face; // Stable witness face or -1; empty without evidence.
    // Signed longitudinal axis of a segmented relief lobe, by manifold component.
    std::vector<Vec3f> relief_axes;
    [[nodiscard]] bool relief_lobe(ComponentId id) const noexcept {
        if (id < 0 || std::size_t(id) >= relief_axes.size())
            return false;
        const auto v = relief_axes[id];
        return v.x != 0.f || v.y != 0.f || v.z != 0.f;
    }
    // High anterior sheet still feeds the tie; the lower fringe does not.
    [[nodiscard]] bool gather_domain(Vec3f q, float r) const noexcept {
        return has_updo_bun && (q.x < .42f * r || (q.z > .88f * r && q.x < .72f * r)) && q.z > -1.32f * r;
    }
    NeuralFlowUsage neural_usage;
};

[[nodiscard]] inline std::int32_t raised_region(const SourceAnalysis &a, const FlowAndFeatures &f,
                                                FaceId face) noexcept {
    if (face < 0)
        return invalid_id;
    if (!f.raised_region_by_face.empty() && f.raised_region_by_face[face] >= 0)
        return f.raised_region_by_face[face];
    const auto component = a.faces[face].component;
    return component >= 0 && std::size_t(component) < f.raised_stems.size() &&
        f.raised_stems[component] >= 0 ? component : invalid_id;
}

// Group 1, spatial_and_manifold.cpp. Builders own their arrays. Const queries
// can run concurrently. Use binned SAH with bounded depth and compact leaves.
[[nodiscard]] TriangleBvh build_sah_bvh(const CanonicalMesh&, std::span<const FaceId> faces);
// Use desktop parallel spatial construction. WASM reserves its pthreads for the solve range pool.
[[nodiscard]] TriangleBvh build_sah_bvh(const CanonicalMesh&, std::span<const FaceId> faces, unsigned threads);
[[nodiscard]] SurfaceCloud build_surface_cloud(std::vector<SurfaceSample> samples);
[[nodiscard]] ManifoldTopology build_manifold_topology(const CanonicalMesh&, std::span<const FaceInfo>);
[[nodiscard]] std::optional<SurfaceHit> ray_cast(const CanonicalMesh&, const TriangleBvh&,
    Vec3f origin, Vec3f unit_direction, float max_distance, FaceId ignore = invalid_id);
// Measured crown surface, below a detached loft when an air gap separates the layers.
[[nodiscard]] std::optional<SurfaceHit> crown_bed_hit(const SourceAnalysis&, float x, float y);
[[nodiscard]] std::optional<SurfaceHit> nearest_exterior(const SourceAnalysis&, Vec3f point,
    float max_distance, const SurfaceFilter& filter = {});
[[nodiscard]] std::optional<SurfaceHit> nearest_exterior_seeded(const SourceAnalysis&, Vec3f point,
    float max_distance, const SurfaceFilter& filter, FaceId seed_face);
[[nodiscard]] bool has_exterior_within(const SourceAnalysis&, Vec3f point,
    float max_distance, const SurfaceFilter& filter = {});
[[nodiscard]] float available_solid_room(const SourceAnalysis&, Vec3f point, float clearance, float limit);
enum class HeadBandStatus : std::uint8_t { clear, near_outside, inside_or_touching };
[[nodiscard]] HeadBandStatus test_explicit_head_band(const SourceAnalysis&, Vec3f point, float outer_radius, float inner_radius);
// A compatible plane is a locally weighted fit of same-sheet samples. Reject
// opposing normals even if the unsigned nearest surface is close.
[[nodiscard]] PlaneSupport compatible_plane(const SourceAnalysis&, Vec3f point,
    float max_distance, const SurfaceFilter&);
// Shared by tracing, nonlocal joins, root construction and crown refill.
// Midpoint and, on longer spans, quarter-point witnesses on the same local shell.
[[nodiscard]] bool source_span_supported(const SourceAnalysis&, Vec3f, Vec3f, float reach,
    ComponentId component = invalid_id);
[[nodiscard]] bool scalp_approach_supported(const SourceAnalysis&, Vec3f, Vec3f, bool check_cavity = true);
inline constexpr float authored_roof_reach = .82f;
[[nodiscard]] bool near_scalp(const ScalpSurface&, Vec3f point, float max_distance);
[[nodiscard]] bool on_part(const SourceAnalysis&, Vec3f) noexcept;
[[nodiscard]] bool crosses_part(const SourceAnalysis&, Vec3f, Vec3f) noexcept;
[[nodiscard]] bool aperture_zone(const SourceAnalysis&, Vec3f) noexcept;
[[nodiscard]] std::optional<ScalpPin> pin_to_scalp(const ScalpSurface&, Vec3f point, float max_reach = INFINITY);
[[nodiscard]] Vec3f scalp_pin_position(const ScalpSurface&, const ScalpPin&) noexcept;
[[nodiscard]] Vec2f scalp_pin_uv(const ScalpSurface&, ScalpFaceId, Vec3f barycentric) noexcept;
// Require a valid explicit pin. Uses the same original floats as MtgScalpBuffers.
[[nodiscard]] Vec3f explicit_scalp_world_pin_position(const ScalpSurface&, const ScalpPin&) noexcept;
[[nodiscard]] float local_sheet_side(Vec3f point, Vec3f seat, Vec3f unit_normal) noexcept;
// Canonical point, bounds and tolerances must be finite (backface tolerance may
// be infinity). Select the nearest point on the requested island, then reject
// an incompatible normal, wrong side or rim clamp without retrying across folds.
[[nodiscard]] std::optional<ExplicitScalpProjection> project_explicit_scalp(
    const ScalpSurface&, Vec3f point, float max_distance, const ScalpProjectionFilter& = {});
// Canonical-space closed capsule against a two-sided sheet, including tangency.
// A zero radius tests the segment itself. Contact at the start counts as a hit.
[[nodiscard]] bool explicit_scalp_sheet_intersects(const ScalpSurface&, Vec3f from, Vec3f to, float radius);
[[nodiscard]] bool open_head_sheet_intersects(const SourceAnalysis&, Vec3f from, Vec3f to, float radius);
// Nearest local point on an open explicit head, with that face's authored
// winding. Use local_sheet_side only where the local head winding is reliable.
[[nodiscard]] std::optional<SurfaceHit> project_open_head(const SourceAnalysis&, Vec3f point, float max_distance);
// First skin seen from above an open head. The projected ball must not straddle
// a rim of the upward-facing patch. Only for automatic scalp fitting.
[[nodiscard]] std::optional<SurfaceHit> project_open_crown(const SourceAnalysis&, Vec3f center, float extent);
// Require a valid explicit scalp pin. Identify the neighboring head face
// within the capture distance and normal cone. The caller verifies launch.
[[nodiscard]] std::optional<SurfaceHit> local_head_contact(
    const SourceAnalysis&, const ScalpPin&, float max_distance, float min_normal_dot);
// Clearance against the inferred head/finite neck and explicit head. Use signed
// interior tests only for closed, oriented solids, and unsigned clearance for
// open barriers. Peeled cavity sheets are tested separately along segments.
[[nodiscard]] float solid_gap(const SourceAnalysis&, Vec3f point);
[[nodiscard]] bool crosses_cavity(const SourceAnalysis&, Vec3f a, Vec3f b);
void fit_tail_scalp(SourceAnalysis&, const SolveOptions&);
[[nodiscard]] SourceAnalysis analyze_source(const MeshView& source, const MeshView* explicit_head,
    const SolveOptions&, MtgSolveStats&, const ExplicitScalpInput* scalp = nullptr);

// Group 1, flow_and_features.cpp. Form per-channel Sobel outer products at
// an adaptive resolution (2K for dense texture evidence). Convert rows to +V.
// Normalize BaseColor and NormalGL tensor energy separately before smoothing
// and blending. Use the signed UV-to-3D Jacobian to project the minor axis.
// Blend the projected axis with the intrinsic minimum-curvature line using
// coherence. At missing/degenerate UVs or low coherence, use geometric flow.
// Use signed hinge rotation to align across true twins while keeping measured
// depth and normal breaks cut.
[[nodiscard]] Vec3f hinge_transport(const SourceAnalysis&, HalfEdgeId from, Vec3f tangent) noexcept;
[[nodiscard]] FlowAndFeatures build_flow_and_features(const MeshView&, const SourceAnalysis&,
    const SolveOptions&, MtgSolveStats&, bool retain_braid_graph, const MtgNeuralFlowPriorV1* prior = nullptr);
// Shared by analysis/flow and final color bake. Sample using the native face
// and its barycentrics. The caller supplies the fallback for a missing hit.
[[nodiscard]] LinearRgb sample_base_color(const MeshView&, const SurfaceRef&, LinearRgb fallback) noexcept;

struct GeodesicField {
    std::vector<float> distance; // Native face domain. +infinity is unreachable.
    std::vector<FaceId> upstream; // Self at a launch, invalid if disconnected.
};

struct PathSample {
    Vec3f position;
    Vec3f outward; // Unit support/reference normal. Remains available off the scan.
    SurfaceRef support;
};

// A local, outward connection from an exact authored pin to a measured shell station.
[[nodiscard]] bool authored_root_entry_supported(const SourceAnalysis&, const ScalpPin&, const PathSample&);

struct TracedPath {
    IndexRange samples;
    FeatureId feature{invalid_id};
    ComponentId component{invalid_id};
    std::int32_t raised_region{invalid_id};
};

struct TraceSet {
    std::vector<TracedPath> paths;
    std::vector<PathSample> samples; // Open, proximal first, owned by this set.
    std::uint32_t refill_paths{};
};

struct StructuralAnalysis {
    SourceAnalysis source;
    FlowAndFeatures flow;
    GeodesicField field;
    TraceSet traces;
};

enum class CurveKind : std::uint8_t { macro_guide, fiber, lateral_fill, posterior_undercoat, crown_bridge, conformal_undercoat };

struct DraftCurve {
    IndexRange points;
    LockId lock_id{invalid_id};
    CurveId guide_curve_index{invalid_id};
    ScalpPin pin;
    FeatureId feature{invalid_id};
    ComponentId source_component{invalid_id};
    ComponentId attachment_component{invalid_id};
    std::int32_t layer{MTG_LAYER_CANOPY};
    std::int32_t foreground_tier{MTG_TIER_BODY};
    std::int32_t updo_region{invalid_id};
    std::int32_t braid_bundle{invalid_id};
    float density_key{};
    float flyaway_key{};
    CurveKind kind{CurveKind::fiber};
    std::uint8_t feather_tip{};
    bool stem_routed{};
    bool thin_tier{};
    Vec3f plume_width_axis{}; // Measured lateral at a stem or relief-lobe entrance; zero for ordinary lanes.
    std::uint32_t scalp_gather_end{}; // Local index of the departure from the scalp gather.
    std::uint32_t scalp_route{}; // Lane route, shared by fibers with the same exterior patch.
    std::uint32_t authored_shell_entry{}; // First measured shell station of a certified gap bridge, or zero.
};

struct DraftPoint {
    PathSample sample;
    float radius{}; // Canonical radius, not diameter.
    float volume_depth{};
    float stream_u{}; // Full-span master arc station.
};

[[nodiscard]] bool supported_front_launch(const SourceAnalysis&, Vec3f from, Vec3f to);
[[nodiscard]] bool authored_root_prefix_supported(
    const SourceAnalysis&, const ScalpPin&, std::span<const DraftPoint> prefix);

struct ScalpRoute {
    ScalpPin pin;
    std::vector<Vec3f> core; // Proximal to distal. Exact scalp point first.
    SurfaceRef shell_entry; // Accepted shell anchor nearest the scalp end of the route.
};

// Cards-only sidecar keyed by the original scalp route (stable through rooting).
// Ordinary lanes retain their oriented SurfaceRef in DraftPoint and are probed
// against the live BVH. Raised lanes have a measured volumetric section here.
// Shared cross-section resolution with PlumeSection. The bounds are in the
// measured (axis, cross(tangent, axis)) basis at sample.position.
inline constexpr std::size_t plume_depth_slices = 17;
struct CardSectionWitness {
    PathSample sample;
    Vec3f axis, tangent;
    float left{}, right{}, thickness{};
    std::array<Vec2f, plume_depth_slices> depth;
    std::int32_t region{invalid_id};
};
using CardWitnesses = std::vector<std::vector<CardSectionWitness>>;

// Resampling can place a station on a chord between faces. Its SurfaceRef
// remains a native-face anchor, with the corresponding input barycentrics.
struct StructuralLane {
    FeatureId feature;
    ComponentId component;
    std::vector<PathSample> points;
    std::vector<float> depth; // Legacy inset heuristic, not a measured interval.
    StructuralLockId structural_lock_id{invalid_id};
    bool posterior{};
    std::int32_t raised_region{invalid_id};
};

struct StreamFrame {
    Vec3f normal, binormal, tangent;
    Vec3f coordinates(Vec3f v) const;
    Vec3f offset(Vec3f v) const;
};

struct StreamSection {
    StreamFrame frame;
    Vec3f outward, lateral; // Source directions expressed in the transported basis.
};

struct PlumeSection {
    static constexpr std::size_t slices = plume_depth_slices;
    std::array<Vec2f, slices> depth{};
    float left{}, right{};
    Vec3f axis, tangent;
    Vec3f offset(float width_u, float depth_u) const;
};

// Direct plane cuts before the legacy station interpolation and fairing.
// A paired-depth bit records two distinct crossings at the given lateral slice.
struct RaisedSectionEvidence {
    PlumeSection cut;
    std::uint32_t paired_depth_mask{};
    bool lateral_observed{};
};

struct PlumeEnvelope {
    std::vector<PlumeSection> stations;
    std::vector<RaisedSectionEvidence> measured; // Retained by the v2 structural policy.
    float widest{};
    float taper_from{1.f};
};

enum class StructuralTip : std::uint8_t { unobserved, tapered, blunt, multi_tip };

struct StructuralBoundaryKnot {
    SurfaceRef support;
    Vec3f position;
    float lateral{}, along{}; // Signed coordinates in the terminal station frame.
};

struct StructuralHem {
    std::vector<StructuralBoundaryKnot> knots;
    std::vector<IndexRange> runs; // Never interpolate across a gap between runs.
    StructuralTip tip{StructuralTip::unobserved};
};

struct StructuralUpdoConnection {
    SurfaceRef a, b;
    FeatureId feature_a, feature_b;
    // Negative for a real welded hinge. Otherwise indexes the accepted RouteLink.
    std::int32_t route_link{invalid_id};
};

struct StructuralLockSet {
    std::vector<StructuralLane> lanes;
    // All four arrays use the lane domain, including unbound rows.
    std::vector<ScalpRoute> scalp_routes;
    std::vector<std::uint8_t> stem_lanes;
    std::vector<std::vector<StreamSection>> sections;
    std::vector<PlumeEnvelope> plumes;
    // A structural_lock_id indexes representative. eligible preserves lane order
    // and can include multiple routes belonging to that same lock.
    std::vector<std::size_t> representative;
    std::vector<std::size_t> eligible;
    std::vector<StructuralHem> hems; // Representative domain, populated by Cards v2.
    std::vector<StructuralUpdoConnection> updo_connections;
};

// Solve-local diagnostics only; never part of the public MtgSolveStats layout.
struct PostpassProfile {
    double ahoge_ms{}, bang_rim_ms{}, crown_bridge_ms{}, root_groom_ms{};
    double rooted_refinement_ms{}, cleanup_ms{};
    std::size_t candidates_synthesized{}, candidates_surviving_rooting{};
    double macro_guides_ms{};
    std::size_t macro_throats{}, forward_gathers{};
};

struct GroomDraft {
    // Guide rows form the prefix. Render spans form a compact
    // suffix, including any additions from the postpasses. Every emitted point
    // has finite position and a strictly positive rest segment to its neighbor.
    std::vector<DraftCurve> curves;
    std::vector<DraftPoint> points;
    std::vector<ScalpRoute> scalp_routes;
    std::uint32_t guide_curve_count{};
    std::uint32_t rejected_candidate_curves{};
    std::uint32_t footprint_rejections{};
    std::uint32_t undercoat_curves{};
    std::uint32_t thin_shell_curves{};
    std::uint32_t unresolved_sampling_curves{};
    bool tracked_plaits{}; // Groom-only section tracking; cards retain the original local feature IDs.
    // Solve-local accelerator ownership. BVH upload is shared by root_groom and
    // rooted_refinement when a later stage opts into the same GPU context.
    std::shared_ptr<GpuSurfaceAccel> gpu_accel;
    GpuAccelStats gpu_attempt;
    PostpassProfile postpass;
};

[[nodiscard]] std::vector<HairStrip> find_hair_strips(const MeshView&, const SourceAnalysis&);
[[nodiscard]] float sample_opacity(const MtgTextureView&, Vec2f uv) noexcept;
[[nodiscard]] Vec3f seat_strip_point(const SourceAnalysis&, Vec3f, float margin);
[[nodiscard]] GroomDraft root_hair_strips(const MeshView&, SourceAnalysis&, FlowAndFeatures&, const SolveOptions&);

struct ExteriorLaneLimits {
    float upper_scalp_z, order_tolerance, min_return_rise;
};

struct ExteriorLaneRange {
    std::size_t first, count;
    bool reverse;
};

[[nodiscard]] ExteriorLaneLimits exterior_lane_limits(const SourceAnalysis&);
[[nodiscard]] ExteriorLaneRange exterior_lane_range(const ExteriorLaneLimits&, std::span<const PathSample>);
[[nodiscard]] ExteriorLaneRange exterior_lane_range(const ExteriorLaneLimits&, std::span<const DraftPoint>,
    bool fixed_launch = false);
[[nodiscard]] bool allows_ascending_tip(const SourceAnalysis&, const FlowAndFeatures&, FeatureId, Vec3f);

// Group 2, geodesic_and_clumps.cpp. Dijkstra starts from all eligible crown
// seeds. Traverse the implicit manifold face graph with positive costs, gated
// by reciprocal flow cuts, and explicit supported RouteLinks. Avoid a full
// sparse-matrix copy. March within triangles with barycentrics and hinge
// transport. Use the potential to orient independently seeded streamlines.
[[nodiscard]] GeodesicField solve_geodesic(const SourceAnalysis&, const FlowAndFeatures&,
    const SolveOptions&);
void rectify_directed_flow(const SourceAnalysis&, FlowAndFeatures&, const GeodesicField&, const SolveOptions&,
    const MtgNeuralFlowPriorV1* prior = nullptr);
// Legacy callers pass their render-budget sampling policy. Cards v2 uses
// the same tracing algorithm with the geometry/precision cap as its count.
[[nodiscard]] TraceSet trace_geodesic_paths(const SourceAnalysis&, const FlowAndFeatures&,
     const GeodesicField&, const SolveOptions&, std::optional<std::uint32_t> legacy_render_budget);
[[nodiscard]] StructuralLockSet build_structural_locks(const StructuralAnalysis&, const SolveOptions&,
     std::uint32_t lock_limit, bool retain_measured_cuts);
// Legacy continuation. Structural IDs seed the original guide prefix. The
// rooting/postpasses own the Groom-specific guide and motion domains.
[[nodiscard]] GroomDraft synthesize_clumps(const StructuralAnalysis&, const SolveOptions&,
     StructuralLockSet&, MtgSolveStats&, CardWitnesses* = nullptr);
// After exterior edits, repair unsafe spans and add a scalp-bound control prefix.
void root_groom(const SourceAnalysis&, const FlowAndFeatures&, const GeodesicField&, const SolveOptions&, GroomDraft&);

// The same radial footprint test used to mask the rooted V048 follicles.
[[nodiscard]] std::optional<SurfaceHit> card_follicle_footprint(const SourceAnalysis&, Vec3f);

// Synchronous disjoint index ranges. Nested calls run on the calling thread.
void parallel_ranges(std::size_t count, std::uint32_t threads, std::size_t grain,
    const std::function<void(std::size_t, std::size_t)> &work);

#if !defined(__EMSCRIPTEN__) || defined(MTG_BUILD_CARDS_V2)
struct CardSolveOptions {
    std::uint32_t seed, triangle_budget, atlas_width, atlas_height, flags;
};

struct CardStorage {
    std::vector<AhCardVertexV1> vertices;
    std::vector<std::uint32_t> indices;
    std::vector<AhCardRangeV1> cards;
    std::array<std::vector<std::uint8_t>, 3> pixels;
    std::array<AhCardAtlasPlaneV1, 3> atlas_planes{};
    std::uint32_t flags{};
};

void fit_cards(const MeshView&, const SourceAnalysis&, const FlowAndFeatures&, const SolveOptions&,
    const GroomDraft&, const CardWitnesses&, const CardSolveOptions&, CardStorage&);
#endif

// Group 2, precision_postpass.cpp. All inputs/lengths are canonical; convert
// physical thresholds through the frame. Preserve scalp pins. Keep geometry
// edits on supported faces/sections and protect the aperture and lock volumes.
void open_ahoge_tips(const SourceAnalysis&, const FlowAndFeatures&, const SolveOptions&,
    GroomDraft&, MtgSolveStats&);
void snap_bang_rim(const SourceAnalysis&, const FlowAndFeatures&, const SolveOptions&, GroomDraft&);
void bridge_crown_gaps(const SourceAnalysis&, const FlowAndFeatures&, const SolveOptions&,
    GroomDraft&, MtgSolveStats&);

// Refine rooted rest geometry while preserving curve order, lock IDs and scalp pins.
[[nodiscard]] double refine_rooted_curves(const SourceAnalysis&, const FlowAndFeatures&, const GeodesicField&,
    const SolveOptions&, GroomDraft&, bool head_groom = false);

// Head hair only, after all dense lane and follower edits. Reuse the exact
// clamped spline and swept-radius tests used by the rooted refinement pass.
[[nodiscard]] std::array<Vec3f, 4> guide_bezier_span(std::span<const DraftPoint>, unsigned span);
[[nodiscard]] bool guide_tube_clear(const SourceAnalysis&, const DraftCurve&, std::span<DraftPoint>,
                                    bool check_inferred = true);
void synthesize_macro_guides(const SourceAnalysis&, const FlowAndFeatures&, const SolveOptions&, GroomDraft&);

// Flat owning arrays to back the C views. Final-stage pack writes native float
// and int32 SoA directly. No reinterpretation of vector structs as float[3*N].
struct CurveStorage {
    std::vector<std::int32_t> offsets;
    std::vector<float> root_uv;
    std::vector<std::int32_t> root_triangle;
    std::vector<float> root_barycentric;
    std::vector<std::int32_t> groom_guide;
    std::vector<std::int32_t> lock_id;
    std::vector<std::int32_t> parent_lock_id;
    std::vector<float> parent_u;
    std::vector<std::int32_t> guide_curve_index;
    std::vector<std::int32_t> volume_layer;
    std::vector<float> volume_depth;
    std::vector<std::uint8_t> feather_tip;
    std::vector<float> density_key;
    std::vector<float> flyaway_key;
    std::vector<std::int32_t> source_component;
    std::vector<std::int32_t> attachment_component;
    std::vector<std::int32_t> foreground_tier;
    std::vector<std::int32_t> updo_region;
    std::vector<std::int32_t> braid_bundle;
    std::vector<std::int32_t> scalp_gather_end;
};

struct PointStorage {
    std::vector<float> positions_xyz;
    std::vector<float> radius;
    std::vector<float> source_color_rgba;
    std::vector<float> clump_offset_xyz;
    std::vector<float> finish_allowance;
    std::vector<float> ombre_factor;
    std::vector<float> ribbon_spread_xyz;
    std::vector<float> ribbon_finish;
    std::vector<float> ribbon_normal_xyz;
    std::vector<float> outward_allowance;
    std::vector<float> flyaway_gain;
    std::vector<float> volume_depth;
    std::vector<float> inner_ao;
    std::vector<float> surf_normal_xyz;
    std::vector<float> cav_eligible;
    std::vector<float> cav_3q;
    std::vector<float> parent_point_u;
    std::vector<float> xpbd_bind_u;
};

struct ScalpStorage {
    std::vector<float> positions_xyz;
    std::vector<std::int32_t> triangle_indices;
    std::vector<float> vertex_uv;
};

struct GroomStorage {
    CurveStorage curves;
    PointStorage points;
    ScalpStorage scalp;
    std::string stats_json;
};

// Bake only after all geometry and bindings are final. Refresh native surface
// hits for moved points, sample linear colors, and bake point masks/normals and
// GN allowances. Apply the canonical-to-world transform once. Use the emitted
// float scalp vertices and final barycentrics to place each pinned first point.
[[nodiscard]] GroomStorage bake_and_pack(const MeshView&, const SourceAnalysis&,
    const FlowAndFeatures&, const SolveOptions&, const GroomDraft&, MtgSolveStats&);

// Group 2, c_api.cpp owns validation, wall-clock times, status conversion,
// TLS diagnostics and the single allocation token. Stage order is analysis,
// flow, geodesics, trace, synthesis, ahoge trim, rim snap, coherence, crown
// bridges, final parent bindings, then bake and pack. Hold temporary
// data in RAII owners, serialize diagnostics and publish immutable C views only
// after all stages succeed. Allocating stages may throw, C exports may not.
//
// Work is per solve. Cap thread fan-out across stages. Stable tie breaks by
// input face/edge ID and stable seed/curve order make IDs independent of thread
// scheduling. Keep raw full-resolution support even if trace work is adaptive.

static_assert(std::endian::native == std::endian::little);
#define MTG_INTERNAL_LAYOUT(type, bytes, alignment) \
    static_assert(std::is_standard_layout_v<type> && std::is_trivially_copyable_v<type> && \
                  sizeof(type) == (bytes) && alignof(type) == (alignment), #type " layout")
MTG_INTERNAL_LAYOUT(Vec2f, 8, 4);
MTG_INTERNAL_LAYOUT(Vec3f, 12, 4);
MTG_INTERNAL_LAYOUT(Vec3d, 24, 8);
MTG_INTERNAL_LAYOUT(Triangle, 12, 4);
MTG_INTERNAL_LAYOUT(Aabb, 24, 4);
MTG_INTERNAL_LAYOUT(CanonicalFrame, 56, 8);
MTG_INTERNAL_LAYOUT(SurfaceRef, 16, 4);
MTG_INTERNAL_LAYOUT(SurfaceHit, 44, 4);
MTG_INTERNAL_LAYOUT(BvhNode, 32, 4);
MTG_INTERNAL_LAYOUT(FaceInfo, 24, 4);
MTG_INTERNAL_LAYOUT(SurfaceSample, 40, 4);
MTG_INTERNAL_LAYOUT(KdNode, 16, 4);
MTG_INTERNAL_LAYOUT(ScalpPin, 24, 4);
MTG_INTERNAL_LAYOUT(ScalpFaceBinding, 16, 4);
MTG_INTERNAL_LAYOUT(PlaneSupport, 48, 4);
MTG_INTERNAL_LAYOUT(FaceFlow, 20, 4);
MTG_INTERNAL_LAYOUT(FeatureRegion, 36, 4);
MTG_INTERNAL_LAYOUT(RouteSeed, 20, 4);
MTG_INTERNAL_LAYOUT(RouteLink, 36, 4);
MTG_INTERNAL_LAYOUT(IndexRange, 8, 4);
MTG_INTERNAL_LAYOUT(PathSample, 40, 4);
MTG_INTERNAL_LAYOUT(TracedPath, 20, 4);
MTG_INTERNAL_LAYOUT(DraftCurve, 104, 4);
MTG_INTERNAL_LAYOUT(DraftPoint, 52, 4);
#undef MTG_INTERNAL_LAYOUT

static_assert(offsetof(SurfaceRef, barycentric) == 4);
static_assert(offsetof(FaceInfo, classification) == 20);
static_assert(offsetof(BvhNode, first) == 24);
static_assert(offsetof(DraftCurve, pin) == 16);
static_assert(offsetof(DraftCurve, authored_shell_entry) == 100);

} // namespace mtg
#pragma pack(pop)

#endif // MESH_TO_GROOM_INTERNAL_HPP
