#pragma once

#include "groom_internal.hpp"

#include <bit>
#include <chrono>
#include <ostream>
#include <numbers>
#include <unordered_map>
#include <algorithm>
#include <cmath>
#include <functional>
#include <limits>
#include <numeric>

namespace mtg {
bool inside_inferred_head(const SourceAnalysis &, Vec3f);
bool explicit_head_clear(const SourceAnalysis &, Vec3f, float);
Vec3f head_clearance_offset(const SourceAnalysis &, Vec3f, float);
bool distal_tube_contains(const SourceAnalysis &, Vec3f, const SurfaceHit &, float);
} // namespace mtg

namespace mtg::precision_detail {

// Keep the inferred guard for open barriers. Closed barriers constrain the
// final spline tube, after source-driven refinement.
inline bool open_head_normal_supported(const SourceAnalysis &a, const SurfaceHit &hit) {
    const auto p = hit.position;
    auto outward = Vec3f{p.x - a.cranial.head_center.x, p.y - a.cranial.head_center.y, p.z - a.cranial.head_center.z};
    if (a.cranial.neck && p.z < a.cranial.neck->z_top && p.z > a.cranial.neck->z_bottom) {
        const auto xy = a.cranial.neck->center_xy;
        outward = {p.x - xy.x, p.y - xy.y, 0.f};
    }
    const auto alignment = local_sheet_side(outward, {}, hit.normal);
    return alignment > .25f * std::sqrt(outward.x * outward.x + outward.y * outward.y + outward.z * outward.z);
}

// The short nearest-face collar remains local to the skin. Farther away only
// a measured crown under the whole footprint can displace the inferred skull.
inline bool open_head_exterior(const SourceAnalysis &a, Vec3f p, float extent) {
    const float collar = .08f * a.cranial.skull_radius;
    auto hit = extent < collar ? project_open_head(a, p, collar - extent) : std::nullopt;
    if (!hit && !a.scalp.is_explicit)
        hit = project_open_crown(a, p, extent);
    if (!hit || !open_head_normal_supported(a, *hit))
        return false;
    const float side = local_sheet_side(p, hit->position, hit->normal);
    // During editing the point may be on the sheet; a certified tube may not.
    return extent == 0.f ? side >= 0.f : side > extent;
}

inline bool open_head_edit_blocked(const SourceAnalysis &a, Vec3f p) {
    if (!a.explicit_head || a.explicit_head->closed_oriented || !inside_inferred_head(a, p))
        return false;
    return !open_head_exterior(a, p, 0.f);
}

struct CellKey {
    int x, y, z, bank;
    bool operator==(const CellKey &) const = default;
};
struct CellHasher {
    std::size_t operator()(CellKey c) const noexcept {
        auto hash = std::uint32_t(c.x) * 0x9e3779b1u;
        hash ^= std::rotl(std::uint32_t(c.y) * 0x85ebca6bu, 11);
        hash ^= std::rotl(std::uint32_t(c.z) * 0xc2b2ae35u, 22);
        return hash ^ (c.bank ? 0x27d4eb2du : 0u);
    }
};
inline CellKey cell_at(Vec3f p, float pitch, bool bank) {
    return {int(std::floor(p.x / pitch)), int(std::floor(p.y / pitch)), int(std::floor(p.z / pitch)), int(bank)};
}

inline Vec3f operator+(Vec3f a, Vec3f b) {
    return {a.x + b.x, a.y + b.y, a.z + b.z};
}
inline Vec3f operator-(Vec3f a, Vec3f b) {
    return {a.x - b.x, a.y - b.y, a.z - b.z};
}
inline Vec3f operator*(Vec3f a, float t) {
    return {a.x * t, a.y * t, a.z * t};
}
inline float dot(Vec3f a, Vec3f b) {
    return a.x * b.x + a.y * b.y + a.z * b.z;
}
inline float length(Vec3f v) {
    return std::sqrt(dot(v, v));
}
inline Vec3f unit(Vec3f v) {
    return v * (1.f / std::max(length(v), 1e-20f));
}
inline Vec3f cross(Vec3f a, Vec3f b) {
    return {a.y*b.z - a.z*b.y, a.z*b.x - a.x*b.z, a.x*b.y - a.y*b.x};
}
inline Vec3f mix(Vec3f a, Vec3f b, float t) {
    return a + (b - a) * t;
}
inline float ease(float x) {
    x = std::clamp(x, 0.f, 1.f);
    return x * x * x * (10 + x * (-15 + 6 * x));
}
inline SurfaceFilter filter_for(const SourceAnalysis &a, const FlowAndFeatures &f, const DraftCurve &c,
                         const PathSample &p) {
    auto face = p.support.face;
    return {p.outward, .60f, face >= 0 ? a.faces[face].component : c.source_component,
            face >= 0 ? f.feature_by_face[face] : c.feature, f.feature_by_face};
}
inline PathSample interpolate(const PathSample &a, const PathSample &b, float t) {
    auto r = t < .5f ? a.support : b.support;
    if (a.support.face == b.support.face)
        r.barycentric = mix(a.support.barycentric, b.support.barycentric, t);
    return {mix(a.position, b.position, t), unit(mix(a.outward, b.outward, t)), r};
}

inline constexpr unsigned refinement_iterations = 6;
inline constexpr unsigned max_curve_controls = 56;
inline constexpr unsigned max_gather_controls = 8;
inline constexpr std::size_t point_budget = 2400000;

struct FlowWitness {
    Vec3f position{}, tangent{}, normal{};
    LockId lock{invalid_id};
    unsigned count{};
};
using CrownFlow = std::unordered_map<CellKey, FlowWitness, CellHasher>;
struct ArcStations {
    std::vector<float> distance;
    void set(std::span<const DraftPoint> path) {
        distance.resize(path.size());
        distance.front() = 0.f;
        for (std::size_t i = 1; i < path.size(); ++i)
            distance[i] = distance[i - 1] + length(path[i].sample.position - path[i - 1].sample.position);
    }
    DraftPoint sample_at(std::span<const DraftPoint> path, float s, std::size_t &j) const {
        while (j + 2 < path.size() && distance[j + 1] < s)
            ++j;
        const float width = distance[j + 1] - distance[j];
        const float t = width > 0.f ? std::clamp((s - distance[j]) / width, 0.f, 1.f) : 0.f;
        const auto &p = path[j], &q = path[j + 1];
        return {interpolate(p.sample, q.sample, t), std::lerp(p.radius, q.radius, t),
                std::lerp(p.volume_depth, q.volume_depth, t), std::lerp(p.stream_u, q.stream_u, t)};
    }
    DraftPoint sample_at(std::span<const DraftPoint> path, float s) const {
        const auto it = std::upper_bound(distance.begin(), distance.end(), s);
        auto segment = std::size_t(std::clamp<std::ptrdiff_t>(it - distance.begin() - 1, 0, path.size() - 2));
        return sample_at(path, s, segment);
    }
};

// Index of the last usable control before a free end rolls under the shell.
unsigned inferred_free_end(const SourceAnalysis &a, const DraftCurve &curve,
                           std::span<const DraftPoint> path);

// The snapshot is limited to the crown portion of each authored curve.
// A circular segment supplies a finite-radius alternative when a single
// cubic cannot enter and leave a tight curl with the measured tangents.
struct CircularSpan {
    Vec3f start{}, axis{}, side{}, end{};
    float sweep{}, radius{}, arc{};

    CircularSpan(Vec3f from, Vec3f forward, Vec3f to) : start(from), axis(forward), end(to) {
        const auto delta = to - from;
        const float along = dot(delta, forward);
        const auto across = delta - forward * along;
        const float lift = length(across);
        const float chord = length(delta);
        if (lift <= 1e-4f * chord) {
            arc = along > 0.f ? chord : 0.f;
            return;
        }
        side = unit(across);
        sweep = 2.f * std::atan2(lift, along);
        radius = chord * chord / (2.f * lift);
        arc = sweep * radius;
    }
    Vec3f at(float t) const {
        if (sweep == 0.f)
            return mix(start, end, t);
        const float angle = sweep * t;
        return start + axis * (radius * std::sin(angle)) + side * (radius * (1.f - std::cos(angle)));
    }
};

struct CrownReference {
    float station{};
    Vec3f direction{}, normal{};
};
using CrownDirections = std::array<CrownReference, 8>;

float turning(Vec3f p, Vec3f q);

// The integrated rotation distinguishes a compact reversal from opposing
// bends in an S. Compactness only selects spans for a source-support test.
template <class Position, class Visit>
void compact_returns(unsigned count, unsigned join, float mm, Position pos, Visit visit) {
    if (count <= join + 4)
        return;
    std::vector<float> distance(count);
    std::vector<Vec3f> rotation(count);
    auto before = unit(pos(join + 1) - pos(join));
    distance[join + 1] = length(pos(join + 1) - pos(join));
    for (unsigned j = join + 1; j + 1 < count; ++j) {
        const auto step = pos(j + 1) - pos(j);
        const float chord = length(step);
        const auto after = unit(step);
        const Vec3f axis{before.y * after.z - before.z * after.y, before.z * after.x - before.x * after.z,
                         before.x * after.y - before.y * after.x};
        rotation[j] = rotation[j - 1] + unit(axis) * turning(before, after);
        distance[j + 1] = distance[j] + chord;
        before = after;
    }
    for (unsigned left = join; left + 4 < count; ++left)
        for (unsigned right = left + 4; right < count; ++right) {
            const float walked = distance[right] - distance[left];
            if (walked > 106.f * mm)
                break;
            const float sweep = length(rotation[right - 1] - rotation[left]);
            if (sweep < 2.80f || walked < 11.f * mm)
                continue;
            const float closure = length(pos(right) - pos(left)) / walked;
            if (closure < .48f)
                visit(left, right, sweep, closure);
        }
}

struct ShaftPeer {
    Vec3f position, tangent;
    CurveId guide;
};
using ShaftField = std::unordered_map<CellKey, std::vector<ShaftPeer>, CellHasher>;

struct SamplingFault {
    unsigned station{};
    float error{};
};
using PostpassClock = std::chrono::steady_clock;
struct RefineDiagnostics {
    double prepare_ms{}, fit_pass1_ms{}, fit_pass2_ms{}, comb_ms{}, siblings_ms{};
    double silhouettes_ms{}, sampling_ms{}, reseat_pack_ms{}, clearance_ms{};
    unsigned fit_second_pass_count{};
    std::size_t fit_pass1_points{}, silhouette_curves_active{}, sampling_unresolved_count{};
    std::uint64_t silhouette_iters_total{}, sampling_donor_candidates_checked{};
    std::uint32_t adjusted{}, trimmed{}, blocked_roots{}, rejected{}, rejected_render{};
    std::uint32_t contact_launches{}, invalid_scalp_pins{}, surviving_scalp_roots{};
    GpuAccelStats gpu;
};
extern thread_local RefineDiagnostics refine_diagnostics;

bool raised_curve(const FlowAndFeatures &f, const DraftCurve &c);
// A tip can descend below the highest scalp vertex and still be free on the
// far side of the crown. Find where the terminal arc reaches a local bed or
// returns to its ascending stem, keeping the descending arc up to that point.
struct AhogeReturn {
    std::size_t apex;
    float station;
};
std::optional<AhogeReturn> ahoge_return_cut(const SourceAnalysis &a, const FlowAndFeatures &f,
                                           const DraftCurve &c, std::span<const DraftPoint> path, unsigned join);
bool crown_sheet_zone(const SourceAnalysis &a, Vec3f p);
bool distal_lock_zone(const SourceAnalysis &a, Vec3f p);
float crown_excess(const SourceAnalysis &a, Vec3f p, float local_gap, float mm);
bool exterior_point_supported(const SourceAnalysis &a, Vec3f p, float mm, bool distal,
                              ComponentId component = invalid_id);
bool exterior_edit_supported(const SourceAnalysis &a, Vec3f from, Vec3f to, float mm, bool check_distal = true);
bool crown_station(const SourceAnalysis &a, const DraftCurve &curve, Vec3f p);
CrownReference measured_flow(const SourceAnalysis &source, const FlowAndFeatures &flow, const CrownFlow &crown,
                             const DraftCurve &curve, const PathSample &p, Vec3f along, Vec3f guide, float mm);
bool reseat_crown_span(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                       float mm, std::vector<DraftPoint> &out, unsigned &new_join);
void return_support_reaches(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                            float mm, std::span<float> reaches);
bool reseat_unsupported_return(const SourceAnalysis &a, std::span<const DraftPoint> path,
                              std::span<const DraftPoint> authored, unsigned join, float mm,
                              std::vector<DraftPoint> &out, unsigned &new_join);
bool trim_free_tip(std::span<const DraftPoint> path, const ArcStations &arc, unsigned join, float end,
                   float mm, std::vector<DraftPoint> &out, bool compact = false);
bool release_folded_tip(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                        float mm, std::vector<DraftPoint> &out);
bool release_unsupported_tail(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                              float mm, std::vector<DraftPoint> &out);
unsigned distal_retrace_cap(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join, float mm);
bool supported_distal_hook(const SourceAnalysis &a, std::span<const DraftPoint> path,
                           const ArcStations &arc, unsigned join, unsigned cut, float mm);
bool open_compact_crown_return(const SourceAnalysis &a, const DraftCurve &curve,
                               std::span<const DraftPoint> path, const ArcStations &arc,
                               unsigned join, float mm, std::vector<DraftPoint> &out);
float closed_return_station(const SourceAnalysis &a, std::span<const DraftPoint> path,
                            const ArcStations &arc, unsigned join, bool raised, float mm, float phase);
bool feather_terminal(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                      std::span<const DraftPoint> guide, unsigned join, float mm, bool has_plait,
                      bool paired_tails, std::vector<DraftPoint> &out, bool preserve_hooks = true);
bool continue_distal_tip(const SourceAnalysis &a, const FlowAndFeatures &flow, const DraftCurve &curve,
                         std::span<const DraftPoint> path, unsigned join, float mm, std::vector<DraftPoint> &out);
bool bed_short_crown_tip(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                         unsigned join, float mm, std::vector<DraftPoint> &out);
bool neck_zone(const SourceAnalysis &a, Vec3f p);
bool lower_return_zone(const SourceAnalysis &a, Vec3f p);
bool release_sparse_return(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                           unsigned join, float mm, const ShaftField &field, std::vector<DraftPoint> &out);
bool release_isolated_neck(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                           unsigned join, float mm, const ShaftField &neck, std::vector<DraftPoint> &out);
bool release_compact_crest(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                            unsigned join, float mm, std::vector<DraftPoint> &out);
bool round_terminal_crest(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                           unsigned join, float mm, std::vector<DraftPoint> &out);
bool fair_raised_crest(const SourceAnalysis &a, const DraftCurve &curve, std::span<const DraftPoint> path,
                       unsigned join, float mm, std::vector<DraftPoint> &out);
float curve_residual(std::span<const DraftPoint> path, unsigned join, float mm, bool physical = true);
SamplingFault sampling_fault(std::span<const DraftPoint> path, unsigned join, float mm,
                             unsigned first = 0, unsigned last = UINT_MAX);
bool finish_sampling(const SourceAnalysis &a, std::span<const DraftPoint> input, unsigned &join,
                     float mm, std::vector<DraftPoint> &out);
DraftPoint at_stream(std::span<const DraftPoint> path, float u);
bool align_with_sibling(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                        std::span<const DraftPoint> sibling, unsigned sibling_join, float mm, bool preserve_launch,
                        std::vector<DraftPoint> &result);
double refine_elapsed(PostpassClock::time_point start);

class CrownContinuations {
    const SourceAnalysis &a;
    const GroomDraft &d;
    const float mm, radius, graft_pitch;
    const Vec3f center;
    struct Downstream {
        std::uint32_t guide, station;
        float fraction;
        Vec3f direction;
    };
    std::unordered_multimap<CellKey, Downstream, CellHasher> downstream;

    std::span<const DraftPoint> path_of(unsigned i) const;
    DraftPoint entry_at(const Downstream &link) const;

public:
    CrownContinuations(const SourceAnalysis &a, const FlowAndFeatures &f, const GroomDraft &d, bool rooted);

    bool graft(std::vector<DraftPoint> &points, const DraftPoint &seat, Vec3f forward, bool bank,
               float depth, float root_radius, bool rooted = false, bool resume_bank = false) const;
};

// The fit starts at the authored positions. Keep those and the original
// normals before crown combing changes work[]. The support refs stay in work.
struct FitPass1Point {
    Vec3f position;
    float return_reach;
    Vec3f outward;
    Vec3f comb;
};
static_assert(sizeof(FitPass1Point) == 40 && alignof(FitPass1Point) == 4);

// Only the per-curve state crosses a GPU dispatch. The lattice, elastic
// solver and resampling scratch belong to the batch worker.
struct PreparedFit {
    std::vector<DraftPoint> work;
    std::vector<FitPass1Point> authored;
    unsigned pass1_pre_{};
    bool pass1_ribbon_{};
    bool preserve_return_support{};
};

class CurveRefiner : private PreparedFit {
    const SourceAnalysis &source;
    const GeodesicField &geodesic;
    const float mm;
    ArcStations arc;
    std::vector<Vec3f> proposal;
    std::vector<float> measure, bending, diagonal, lower, second, return_reach;

    bool return_supported(Vec3f position, float reach) const;
    std::vector<DraftPoint> controls;
    std::vector<unsigned> sites;
    static constexpr unsigned chord_choices = 12;
    struct Chord {
        Vec3f direction;
        float length_mm{};
        float cost{INFINITY};
        unsigned previous{}, count{}, prefix_count{};
    };
    std::vector<std::array<Chord, chord_choices>> incoming;

    bool barrier_clear(Vec3f a, Vec3f b) const;

    bool fit_span(Vec3f a, Vec3f b) const;

    // Project into a tube about the measured lane. Its tighter normal bound
    // preserves the outer silhouette and the cross-section of raised ribbons.
    Vec3f limit_motion(Vec3f candidate, unsigned j, float reach, float normal_reach) const;

    void trim_return(const DraftCurve &curve, unsigned pre, bool preserve_hooks);

    void remove_repeated_stroke(unsigned pre, bool ribbon);

    void fit_bends(unsigned pre, bool ribbon);



    // Solve the banded elastic-bending energy for severe intervals. Weight
    // second differences where the rod has a discontinuity and use the
    // measured lane as the positional constraint. The tridiagonal product
    // leaves a pentadiagonal system shared by all three coordinates.
    void relax_elastic(unsigned pre, bool ribbon);

    // Search the arc-station lattice in order. A state owns the two ends of
    // one chord, so adjacent tangents, physical curvature and prefix length
    // can be evaluated before committing the next control.
    unsigned choose_stations(unsigned gather, float spacing, bool ribbon, bool tight_budget = false);

    void relax_controls(unsigned join, bool ribbon);


    void redistribute_residual_chords(unsigned &join, bool ribbon);

    void fair_residual_bends(unsigned &gather, bool recover = false, bool ribbon = false);

    // The discrete search has finite spacing. Give a capped strand a final
    // continuous allocation when a coarse station would leave a long chord.
    // Both ends and the scalp prefix remain fixed.
    void redistribute_long_strand(unsigned join, bool ribbon);

    // Relax a short window as a coupled rod. A bend constraint pulls on
    // both of its chords, so a tight station cannot absorb all of the motion.
    void relax_emitted_bends(unsigned gather, bool ribbon, bool recover = false);

    // Refit the visible scalp launch after station selection. Taking a chord
    // through a densely sampled launch flattens the bend where it emerges and
    // exposes a row of apparent cut ends along the part. Keep the follicle
    // and the measured shaft intact and fit the bend between them.
    unsigned roll_part_launch(const DraftCurve &curve, unsigned gather);

    // Round visibly polygonal corners where both adjacent chords have enough
    // room for a real fillet. Arc radius and chord length are physical, so a
    // tighter station count alone cannot make an unsupported corner acceptable.
    void round_supported_corners(unsigned &gather, bool ribbon);

    // Fit a C2 curve to a remaining rough span. Convolving the arc-length
    // polyline with a triangular kernel rounds each change of slope with a
    // cubic of finite support. Odd reflection preserves the two end positions.
    unsigned filter_residual(std::span<const DraftPoint> path, unsigned gather, bool ribbon,
                             float &best, std::vector<DraftPoint> &result);

    // Give the elastic fit room to move on each side of a compressed turn.
    // Extra stations are constrained by the same tube and physical chord
    // limits as the main fit. Unchanged straight spans pay for them at the cap.
    unsigned expand_bending_span(std::span<const DraftPoint> path, unsigned join, bool ribbon,
                                 std::vector<DraftPoint> &output);

public:
    CurveRefiner(const SourceAnalysis &a, const GeodesicField &g);

    void prepare_pass1(const DraftCurve &, std::span<const DraftPoint>, const CrownDirections &,
                       bool preserve_hooks = true);
    void run_pass1_cpu();
    unsigned finish_pass1(const DraftCurve &, float base_spacing, std::vector<DraftPoint> &output);
    [[nodiscard]] std::size_t pass1_size() const noexcept { return work.size(); }
    void swap_prepared(PreparedFit &fit) noexcept { std::swap(static_cast<PreparedFit &>(*this), fit); }
    void apply_pass1_positions(std::span<const Vec3f> positions);

    void resume_bending(std::span<DraftPoint> path, unsigned gather);

    unsigned recover(std::span<const DraftPoint> path, unsigned join, bool ribbon,
                     std::vector<DraftPoint> &result);

    // sample_cap is shared by the budget allocator with a lower density in
    // large solves. The geometric maximum takes priority over this target.
    unsigned run(const DraftCurve &curve, std::span<const DraftPoint> path, float base_spacing,
                 const CrownDirections &directions, std::vector<DraftPoint> &output, bool preserve_hooks = true);
};

} // namespace mtg::precision_detail
