#ifndef MESH_TO_GROOM_GEODESIC_INTERNAL_HPP
#define MESH_TO_GROOM_GEODESIC_INTERNAL_HPP

#include "groom_internal.hpp"

#include <algorithm>
#include <cmath>
#include <functional>

namespace mtg {
bool explicit_head_clear(const SourceAnalysis &, Vec3f, float);
float available_solid_room(const SourceAnalysis &, Vec3f, float, float);
// Group-local scheduler in c_api.cpp. Each range writes independent output rows.
void parallel_ranges(std::size_t, std::uint32_t, std::size_t,
                     const std::function<void(std::size_t, std::size_t)> &);

namespace geodesic_detail {
inline Vec3f operator+(Vec3f a, Vec3f b) {
    return {a.x + b.x, a.y + b.y, a.z + b.z};
}
inline Vec3f operator-(Vec3f a, Vec3f b) {
    return {a.x - b.x, a.y - b.y, a.z - b.z};
}
inline Vec3f operator*(Vec3f a, float s) {
    return {a.x * s, a.y * s, a.z * s};
}
inline float dot(Vec3f a, Vec3f b) {
    return a.x * b.x + a.y * b.y + a.z * b.z;
}
inline Vec3f cross(Vec3f a, Vec3f b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline float length(Vec3f a) {
    return std::sqrt(dot(a, a));
}
inline Vec3f unit(Vec3f a) {
    return a * (1.f / std::max(length(a), 1e-20f));
}
inline Vec3f mix(Vec3f a, Vec3f b, float t) {
    return a + (b - a) * t;
}
inline float smooth(float t) {
    t = std::clamp(t, 0.f, 1.f);
    return t * t * (3.f - 2.f * t);
}

inline Vec3f position(const SourceAnalysis &a, SurfaceRef r) {
    const auto &t = a.mesh.triangles[r.face];
    const auto &v = a.mesh.vertices;
    return v[t[0]] * r.barycentric.x + v[t[1]] * r.barycentric.y + v[t[2]] * r.barycentric.z;
}

inline PathSample blend(const PathSample &a, const PathSample &b, float t) {
    auto ref = t < .5f ? a.support : b.support;
    if (a.support.face == b.support.face)
        ref.barycentric = mix(a.support.barycentric, b.support.barycentric, t);
    return {mix(a.position, b.position, t), unit(mix(a.outward, b.outward, t)), ref};
}
inline std::uint32_t hash32(std::uint32_t x) {
    x ^= x >> 16;
    x *= 0x7feb352du;
    x ^= x >> 15;
    x *= 0x846ca68bu;
    return x ^ (x >> 16);
}
inline float random01(std::uint32_t seed) {
    return static_cast<float>(hash32(seed) >> 8) * 0x1p-24f;
}
inline FeatureKind kind(const FlowAndFeatures &f, FeatureId id) {
    return f.features.at(id).kind;
}

inline bool active(const SourceAnalysis &a, FaceId i) {
    return i >= 0 && std::size_t(i) < a.faces.size() && a.faces[i].classification == FaceClass::exterior;
}
inline HalfEdgeId neighbor(const SourceAnalysis &a, const FlowAndFeatures &f, FaceId i, int k) {
    const auto h = a.topology.twin[3 * std::size_t(i) + k];
    if (h < 0 || (f.flow[i].cut_edges & (1u << k)) || (f.flow[h / 3].cut_edges & (1u << (h % 3))) ||
        (!f.raised_region_by_face.empty() && f.raised_region_by_face[i] != f.raised_region_by_face[h / 3]))
        return -1;
    return h;
}
struct Arc {
    std::vector<float> s;
    explicit Arc(std::span<const PathSample> path) : s(path.size()) {
        for (std::size_t i = 1; i < s.size(); ++i)
            s[i] = s[i - 1] + length(path[i].position - path[i - 1].position);
    }
    PathSample at(std::span<const PathSample> path, float u) const {
        const float d = std::clamp(u, 0.f, 1.f) * s.back();
        const auto it = std::lower_bound(s.begin() + 1, s.end(), d);
        const std::size_t i = std::min<std::size_t>(s.size() - 1, it - s.begin());
        return blend(path[i - 1], path[i],
                     std::clamp((d - s[i - 1]) / std::max(s[i] - s[i - 1], 1e-20f), 0.f, 1.f));
    }
};

inline SurfaceRef across(const SourceAnalysis &a, SurfaceRef source, HalfEdgeId twin, int k) {
    const FaceId other = twin / 3;
    const int j = twin % 3;
    const auto &t = a.mesh.triangles[source.face];
    const auto &dst = a.mesh.triangles[other];
    std::array<float, 3> w{source.barycentric.x, source.barycentric.y, source.barycentric.z}, out{};
    bool same = a.topology.welded_vertex[t[(k + 1) % 3]] == a.topology.welded_vertex[dst[(j + 1) % 3]];
    out[(j + 1) % 3] = w[(k + (same ? 1 : 2)) % 3];
    out[(j + 2) % 3] = 1 - out[(j + 1) % 3];
    return {other, {out[0], out[1], out[2]}};
}

inline Vec3f tangent(Vec3f v, Vec3f n) { return v - n * dot(v, n); }

struct Cell {
    int x, y, z;
    bool operator==(const Cell &) const = default;
};
struct CellHash {
    std::size_t operator()(Cell c) const noexcept {
        return hash32(std::uint32_t(c.x) ^ hash32(std::uint32_t(c.y) ^ hash32(std::uint32_t(c.z))));
    }
};
// Coverage has a surface domain as well as a spatial one. Keep the spatial
// grid used for physical follicle separation independent of these domains.
struct CoverageCell {
    Cell cell;
    ComponentId component;
    ComponentId island{invalid_id};
    bool operator==(const CoverageCell &) const = default;
};
struct CoverageCellHash {
    std::size_t operator()(const CoverageCell &key) const noexcept {
        return hash32(std::uint32_t(CellHash{}(key.cell)) ^ hash32(std::uint32_t(key.component)) ^
                      hash32(std::uint32_t(key.island) ^ 0x9e3779b9u));
    }
};

inline Cell cell_at(Vec3f p, float inverse) {
    return {int(std::floor(p.x * inverse)), int(std::floor(p.y * inverse)), int(std::floor(p.z * inverse))};
}

// A skin-tight scalp can sit farther below the source shell than the Auto cap.
// This is a search bound only: the landing still needs a clear supported route.
inline constexpr float authored_loft_min_scene_mm = 12.f;

// Per-fiber witnesses bound where the fit may depart from a measured rail.
// A plait or a suspended accent can carry tighter turns than a loose sheet.
struct FiberProfile {
    float corner_cos;
    float return_clearance;
    float repair_reach;
    bool ascending_feature;
    bool stem;
    bool scalp_fill;
};

struct RootedFiber {
    std::vector<DraftPoint> points;
    std::uint32_t gather{};
    std::uint32_t surface_rail_start{};
    std::uint32_t authored_shell_entry{};
};

// Solve-local only. Sample the potential on the binding chart, not the
// (often disconnected) exterior or the motion-lock clustering domain.
struct FlowBasin {
    std::vector<Vec3f> gradient;
    Vec3f direction(const SourceAnalysis &, ScalpPin) const;
};
struct LaunchPlan {
    ScalpPin seat;
    Vec3f forward, transverse;
    float offset{};
};
struct RailFamily {
    LaunchPlan launch;
    std::vector<std::pair<float, std::size_t>> order;
};

struct MasterStream {
    DraftCurve curve;
    RootedFiber fiber;
    std::vector<DraftPoint> exterior;
    std::optional<ScalpRoute> routed_channel;
    LaunchPlan launch;
    bool grafted{};
};

// Measured shell/scalp geometry and structural guide grouping.
std::optional<ScalpPin> region_pin(const SourceAnalysis &a, Vec3f point, float reach,
                                   Vec3f hint = {}, const ScalpPin *previous = nullptr);
bool open_barrier_crossed(const SourceAnalysis &a, Vec3f from, Vec3f to);
bool supported_chord(const SourceAnalysis &a, const PathSample &l, const PathSample &r, float embedded);
bool cavity_clear(const SourceAnalysis &a, Vec3f from, Vec3f to);
Vec3f inset_core(const SourceAnalysis &a, const PathSample &p);
float turn_cos(Vec3f a, Vec3f b, Vec3f c);
std::optional<Vec3f> core_bypass(const SourceAnalysis &a, Vec3f from, Vec3f to, Vec3f normal);
std::optional<ScalpPin> local_scalp_pin(const SourceAnalysis &a, const PathSample &front, Vec3f inset);
ScalpRoute scalp_route(const SourceAnalysis &a, const GeodesicField &g, PathSample front, bool stem = false,
                       bool shallow = false, bool allow_raised_entry = false);

class ScalpRouteTreeCache {
public:
    struct ModeTable {
        std::vector<std::uint8_t> computed;
        std::vector<ScalpRoute> routes;
    };
    void build(const SourceAnalysis &a, const GeodesicField &g, const SolveOptions &o,
               std::span<const std::pair<FaceId, std::uint8_t>> requests);
    [[nodiscard]] ScalpRoute query(const SourceAnalysis &a, const GeodesicField &g, PathSample front,
                                   bool stem, bool shallow) const;
private:
    ModeTable modes_[4];
};
Vec3f scalp_normal(const SourceAnalysis &a, ScalpPin pin);
Vec3f scalp_flow(const SourceAnalysis &a, Vec3f p, Vec3f n);
bool append_surface(const SourceAnalysis &a, const DraftPoint &left, const DraftPoint &right,
                    unsigned remaining, std::vector<DraftPoint> &out);
void group_motion_locks(const SourceAnalysis &a, GroomDraft &draft);

// Root fitting consumes the structural lane witnesses and emits bound controls.
FiberProfile fiber_profile(const SourceAnalysis &a, const FlowAndFeatures &flow, const DraftCurve &curve,
                           std::span<const DraftPoint> points);
bool repair_stream(const SourceAnalysis &a, std::span<const DraftPoint> input, const DraftCurve &curve,
                   const ExteriorLaneLimits &limits, const FiberProfile &profile, std::vector<DraftPoint> &output);
std::optional<ScalpPin> root_on_route(const SourceAnalysis &a, const ScalpRoute &route,
                                     std::span<const DraftPoint> exterior, const DraftCurve &curve,
                                     const FiberProfile &profile, RootedFiber &fiber,
                                     const LaunchPlan &plan = {});
std::size_t crown_return_end(const SourceAnalysis &, const DraftCurve &, std::span<const DraftPoint>);
// Rebind one side of a gather independently. Donor stations and newly
// interpolated controls need not share the recipient's parameterization.
inline bool assign_arc_stations(std::span<DraftPoint> piece, float start_u, float end_u) {
    const auto step = [&](std::size_t j) { return length(piece[j].sample.position - piece[j - 1].sample.position); };
    float arc = 0.f;
    for (std::size_t j = 1; j < piece.size(); ++j)
        arc += step(j);
    if (arc == 0.f)
        return false;
    piece.front().stream_u = start_u;
    float distance = 0.f;
    for (std::size_t j = 1; j + 1 < piece.size(); ++j) {
        distance += step(j);
        piece[j].stream_u = std::lerp(start_u, end_u, distance / arc);
    }
    piece.back().stream_u = end_u;
    return true;
}
void settle_launches(const SourceAnalysis &, const FlowAndFeatures &, GroomDraft &, std::uint32_t thread_count);
void compact_fiber(const SourceAnalysis &a, const SolveOptions &o, const FiberProfile &profile,
                   RootedFiber &fiber);
bool offset_rooted_master(const SourceAnalysis &a, const RootedFiber &master, const DraftCurve &curve,
                          const FiberProfile &profile, float radius, float depth, RootedFiber &fiber);
void bind_fiber(const SourceAnalysis &a, const SolveOptions &o, const DraftCurve &curve,
                RootedFiber &fiber, float gather_u);
float gather_fraction(const RootedFiber &fiber);
bool has_sharp_joint(std::span<const DraftPoint> path);
bool rebuild_stem_offsets(const SourceAnalysis &a, const RootedFiber &master, const FiberProfile &profile,
                          RootedFiber &fiber, Vec3f measured_axis);
void graft_distal_streams(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o,
                          const GroomDraft &d, const ExteriorLaneLimits &limits,
                          std::span<const std::vector<std::size_t>> lanes, std::span<MasterStream> streams);

} // namespace geodesic_detail
} // namespace mtg

#endif // MESH_TO_GROOM_GEODESIC_INTERNAL_HPP
