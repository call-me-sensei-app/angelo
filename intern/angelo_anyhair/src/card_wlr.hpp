#pragma once
#if defined(MTG_BUILD_CARDS_V2)
#include "structural_evidence.hpp"

namespace mtg::wlr {
inline constexpr std::array<float, 4> scales{.025f, .05f, .10f, .20f};
enum class Bound : unsigned char { missing, lower, valley, rim };
enum class Seed : unsigned char { crest, apex, rim, parting };
enum class Endpoint {
    Unresolved,
    ScalpRoot,
    ParentContinuation,
    ConcealedRoot,
    ObservedApex,
    ObservedCut,
    ObservedRound,
    CrownRoot,
    PartRoot,
    CoverageTip
};
inline const char *endpoint_name(Endpoint state) {
    constexpr const char *names[]{"Unresolved",   "ScalpRoot",   "ParentContinuation", "ConcealedRoot",
                                  "ObservedApex", "ObservedCut", "ObservedRound", "CrownRoot", "PartRoot", "CoverageTip"};
    return names[static_cast<unsigned>(state)];
}
struct RibbonObservation {
    SurfaceRef witness;
    Vec3f position, tangent, normal;
    float flow_conf{}, ridge_conf{}, left_dist{}, right_dist{};
    Bound left{}, right{};
};
struct VisibleSpan {
    std::vector<RibbonObservation> samples;
    Seed seed{};
    int rim_id{-1};
    bool braid{};
    float confidence{};
};
struct DepthOrder {
    FaceId covering_face;
    Vec3f hit;
    float clearance;
};
struct HiddenSpan {
    std::vector<Vec3f> points;
    std::vector<DepthOrder> depth_order; // One foreground witness per interior sample.
    float cost{};
};
struct RibbonHypothesis {
    Endpoint root_state{}, terminal_state{};
    unsigned continuations{};
    std::vector<RibbonObservation> proximal; // Exterior geodesic before the original visible trace.
    std::vector<VisibleSpan> visible_spans;
    std::vector<HiddenSpan> hidden_spans;
    float confidence{};
};
struct RimCurveEvidence {
    std::vector<Vec3f> points;
    bool blunt{};
};
struct FaceEvidence {
    Vec3f center, tangent;
    std::array<float, 4> k_perp{}, k_parallel{}; // Inverse canonical distance.
    unsigned resolved{}, persistent{};           // Scale bitmasks; never use an unresolved curvature.
    float ridge{}, valley{};
};
// Height-indexed sections of distal free hair. Coordinates and areas here
// are in head-relative R and R squared, independent of mesh tessellation.
struct HangingSample {
    Vec3f p;
    float area;
    FaceId face;
};
struct HangingField {
    static constexpr float top = .84f, step = .16f;
    std::vector<std::vector<HangingSample>> sections;
    bool paired{}, braided{};
};
struct WlrEvidenceGraph {
    HangingField hanging;
    std::vector<FaceEvidence> faces;
    std::vector<RimCurveEvidence> rims;
    std::vector<RibbonHypothesis> hypotheses;
    unsigned rejected_bridges{}, unresolved_regions{}, valley_stops{};
};

// Borrowed, canonical, input-face order. Zero confidence means missing, not negative.
template <std::size_t N> struct Prediction {
    std::array<float, N> value{}, confidence{};
};
struct NeuralFace {
    Prediction<3> flow, crest_offset;
    Prediction<1> polarity, crest, lateral, progress;
    Prediction<5> section;
    Prediction<6> events;
};
struct NeuralEdge {
    std::array<VertexId, 2> welded;
    Prediction<3> evidence;
};
struct NeuralPair {
    FaceId from, to;
    Prediction<3> continuation, depth_order;
};
struct WlrNeuralPrior {
    std::uint64_t mesh_key{}; // Includes canonical frame, radius and ordered geometry.
    std::span<const NeuralFace> faces;
    std::span<const NeuralEdge> edges;
    std::span<const NeuralPair> pairs; // Directed endpoint face keys, not packed IDs.
};
std::uint64_t mesh_key(const SourceAnalysis &);
WlrEvidenceGraph build_evidence(const StructuralAnalysis &, const SolveOptions &, const WlrNeuralPrior * = nullptr);
void dump_shadow(const char *, const SourceAnalysis &, const WlrEvidenceGraph &);

inline Vec3f surface_position(const SourceAnalysis &s, SurfaceRef ref) {
    using namespace structural_math;
    const auto [i, j, k] = s.mesh.triangles[ref.face];
    const auto [x, y, z] = ref.barycentric;
    return s.mesh.vertices[i] * x + s.mesh.vertices[j] * y + s.mesh.vertices[k] * z;
}

// Proximal-first attachment route, through the shared Groom predecessor forest.
struct RootRoute {
    std::vector<SurfaceRef> stations;
    Endpoint root{};
};
RootRoute trace_attachment(const StructuralAnalysis &, SurfaceRef distal);
enum class CoverageTrace { geodesic, flow, meridian };
RootRoute trace_coverage(const StructuralAnalysis &, SurfaceRef seed, CoverageTrace);
RootRoute trace_visible_course(const StructuralAnalysis &, SurfaceRef seed, Vec3f view, bool forehead = false);
inline bool coverage_aperture(Vec3f normalized) {
    return (normalized.x > .1f && std::abs(normalized.y) < .84f && normalized.z < .10f) ||
           (normalized.x > -.2f && std::abs(normalized.y) < .75f && normalized.z < -.48f);
}
bool loft_layer_conflict(const std::array<Vec3f, 3> &, const CanonicalMesh &, const TriangleBvh &, float clearance);
bool loft_barrier_touch(const std::array<Vec3f, 3> &, const CanonicalMesh &, const TriangleBvh &, float clearance);

using Ring = std::array<Vec3f, 4>; // L, exterior crest, R, backing
enum class End { pointed, rounded, blunt };
struct FittedRimCurve {
    std::vector<Vec3f> points;
    std::vector<float> arc;
    bool blunt{};
};
struct FittedRibbon {
    Endpoint root_state{}, terminal_state{};
    unsigned continuations{};
    int parent{invalid_id};
    bool hanging{};
    float root_extension{}, root_shift{}, contact_gap{-1};
    int terminal_support{};
    float terminal_gap{-1};
    int id{}, rim{-1}, bundle{-1}, braid_band{-1};
    const char *role{"MainLock"};
    End terminal{End::pointed};
    float length{}, confidence{}, rim_error{}, surface_error{}, turn{}, spike{}, rim_lo{}, rim_hi{};
    std::vector<Ring> rings;
    std::optional<Vec3f> apex;
    std::vector<FaceId> support;
    int cost() const { return 8 * (int(rings.size()) - 1) + (apex ? 6 : 4); }
};
struct BedStrip : FittedRibbon {
    int owner{}, neighbor{};
};
struct Crossing {
    int first, second;
    float u, v;
    Vec3f axis;
    int sign;
};
// One open, welded scalp surface, with a single vertex at the pole.
struct ScalpShell {
    std::vector<Vec3f> points;
    std::vector<std::array<unsigned, 3>> faces;
    std::vector<SurfaceRef> witnesses;
    unsigned sectors{};
};
struct WlrSolution {
    ScalpShell scalp;
    unsigned rejected_roots{}, visible_links{}, rejected_terminals{};
    unsigned exclusion_rejections{}, fitted_candidates{}, lod_candidates{}, hanging_root_rejections{}, hanging_root_extensions{}, recovered_roots{};
    unsigned root_no_contact{}, root_refit_failures{}, root_order_failures{}, terminal_refit_failures{};
    unsigned bed_route_rejections{}, bed_clearance_rejections{}, bed_collision_rejections{}, envelope_cells{}, bald_cells{};
    double envelope_area{}, uncovered_area{};
    bool skip_base{}, only_base{};
    std::vector<FittedRimCurve> rims;
    std::vector<FittedRibbon> ribbons;
    std::vector<BedStrip> bed;
    std::vector<Crossing> crossings;
    int budget{}, triangles{}, required{}, uncovered{};
    int orders{}, inversions{}, swaps{}, concealed_rejections{}, exterior_promotions{};
    unsigned hanging_budget_rejections{};
};
WlrSolution fit_ribbons(const StructuralAnalysis &, const WlrEvidenceGraph &);
void solve_coverage(const StructuralAnalysis &, const WlrEvidenceGraph &, int budget, WlrSolution &, bool opaque);
void dump_solution(const char *, const SourceAnalysis &, const WlrSolution &);
} // namespace mtg::wlr
#endif
