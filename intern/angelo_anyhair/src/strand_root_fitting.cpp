#include <cmath> // INFINITY in groom_internal.hpp

#include "geodesic_internal.hpp"
#include "explicit_root_support.hpp"

#include <bit>
#include <limits>
#include <numbers>
#include <numeric>
#include <algorithm>
#include <unordered_map>

namespace mtg {
using namespace geodesic_detail;

namespace {

// Each jet is differentiated with respect to the same physical station, so
// adjacent pieces share position, tangent and curvature. Sampling is deliberately
// independent of the number and spacing of the authored exterior controls.
struct FollicleJet {
    Vec3f position, tangent, curvature;
};

Vec3f follicle_section(const FollicleJet &a, const FollicleJet &b, float length, float t) {
    const float u = 1.f - t;
    const float t2 = t * t, t3 = t2 * t, u2 = u * u, u3 = u2 * u;
    const auto da = a.tangent * length, db = b.tangent * length;
    const auto dda = a.curvature * (length * length), ddb = b.curvature * (length * length);
    return mix(a.position, b.position, t3 * (10.f + t * (-15.f + 6.f * t))) +
           da * (t * u3 * (1.f + 3.f * t)) - db * (u * t3 * (1.f + 3.f * u)) +
           dda * (.5f * t2 * u3) + ddb * (.5f * t3 * u2);
}

} // namespace

FiberProfile geodesic_detail::fiber_profile(const SourceAnalysis &a, const FlowAndFeatures &flow, const DraftCurve &curve,
                           std::span<const DraftPoint> points) {
    const float r = a.cranial.skull_radius;
    const auto q = points.back().sample.position - a.cranial.head_center;
    const auto p = points.front().sample.position - a.cranial.head_center;
    const auto start_face = points.front().sample.support.face;
    const auto end_face = points.back().sample.support.face;
    const bool mounted = start_face >= 0 && end_face >= 0 && std::abs(q.y) > .60f * r &&
        length(q - p) < 1.20f * r && a.faces[start_face].component != a.faces[end_face].component;
    const bool sculpted = curve.braid_bundle >= 0 || curve.updo_region == MTG_UPDO_COIL || mounted ||
        (q.z > .94f * r && length(q) > 1.20f * r);
    const float mm = a.frame.canonical_mm(1);
    const bool stem = curve.stem_routed || kind(flow, curve.feature) == FeatureKind::ahoge;
    const bool ascending = stem || curve.updo_region == MTG_UPDO_COIL ||
                           (curve.braid_bundle >= 0 && flow.relief_lobe(curve.source_component));
    const bool scalp_fill = curve.kind == CurveKind::crown_bridge;
    return sculpted || stem ? FiberProfile{.04f, .25f * mm, 3.5f * mm, ascending, stem, scalp_fill}
                           : FiberProfile{.24f, .45f * mm, 6.5f * mm, ascending, stem, scalp_fill};
}

namespace {

DraftPoint interpolate(const DraftPoint &a, const DraftPoint &b, float t) {
    return {blend(a.sample, b.sample, t), std::lerp(a.radius, b.radius, t),
            std::lerp(a.volume_depth, b.volume_depth, t)};
}

// Closest points on the two finite segments. Clamp again after projecting
// onto an endpoint, including the near-parallel case.
float segment_gap_sq(Vec3f a, Vec3f b, Vec3f c, Vec3f d) {
    const auto u = b - a, v = d - c, w = a - c;
    const float uu = dot(u, u), vv = dot(v, v), uv = dot(u, v);
    const float uw = dot(u, w), vw = dot(v, w), det = uu * vv - uv * uv;
    float s = det > uu * vv * 1e-5f ? std::clamp((uv * vw - vv * uw) / det, 0.f, 1.f) : 0.f;
    const float t = std::clamp((vw + s * uv) / vv, 0.f, 1.f);
    s = std::clamp((t * uv - uw) / uu, 0.f, 1.f);
    const auto gap = w + u * s - v * t;
    return dot(gap, gap);
}

// Treat close opposed passes during emergence as folds even when their
// individual turns are well sampled. This extra clearance applies only
// in the cranial cap, before the strand commits to a sculpted exterior.
struct CrownFold {
    Vec3f center;
    float radius{};
    float clearance{};
    std::size_t gather{};
};

std::optional<std::array<std::size_t, 2>> near_return(std::span<const DraftPoint> points,
                                                      float clearance, CrownFold fold = {},
                                                      std::size_t max_i = std::numeric_limits<std::size_t>::max()) {
    if (points.size() < 4)
        return {};
    const std::size_t nseg = points.size() - 1;
    thread_local std::vector<Vec3f> seg_u, seg_mid;
    thread_local std::vector<float> seg_len, seg_arc;
    seg_u.resize(nseg);
    seg_mid.resize(nseg);
    seg_len.resize(nseg);
    seg_arc.resize(nseg);
    float acc = 0.f;
    for (std::size_t k = 0; k < nseg; ++k) {
        const auto p0 = points[k].sample.position, p1 = points[k + 1].sample.position;
        const auto u = p1 - p0;
        const float l = length(u);
        seg_u[k] = u;
        seg_len[k] = l;
        seg_mid[k] = mix(p0, p1, .5f);
        seg_arc[k] = acc;
        acc += l;
    }
    const float crown = fold.center.z + .65f * fold.radius;
    const float crown_extent_sq = 1.75f * fold.radius * fold.radius;
    const float min_arc = 4.f * clearance;
    const std::size_t i_limit = std::min(max_i, points.size() - 3);
    for (std::size_t i = 0; i < i_limit; ++i) {
        const auto a = points[i].sample.position, b = points[i + 1].sample.position;
        const auto u = seg_u[i];
        const float len = seg_len[i];
        const auto center = seg_mid[i];
        const auto radial = center - fold.center;
        const bool proximal_crown = i < fold.gather && center.z > crown && dot(radial, radial) < crown_extent_sq;
        const float base_arc = seg_arc[i + 1];
        for (std::size_t j = i + 2; j < nseg; ++j) {
            const float arc = seg_arc[j] - base_arc;
            if (arc < min_arc)
                continue;
            const auto other = seg_mid[j];
            const float width = seg_len[j];
            const float max_gap = proximal_crown && j <= fold.gather + 2 ? std::max(fold.clearance, clearance) : clearance;
            const float quick_reach = .5f * (len + width) + max_gap;
            const auto delta = other - center;
            const float dist2 = dot(delta, delta);
            if (dist2 >= quick_reach * quick_reach)
                continue;
            const auto v = seg_u[j];
            const auto q = other - fold.center;
            const bool opposed = proximal_crown && j <= fold.gather + 2 && other.z > crown &&
                dot(q, q) < crown_extent_sq && arc < .26f * fold.radius && dot(u, v) < -.70f * len * width;
            const float gap = opposed ? fold.clearance : clearance;
            const float reach = .5f * (len + width) + gap;
            if (dist2 < reach * reach && segment_gap_sq(a, b, points[j].sample.position, points[j + 1].sample.position) < gap * gap)
                return std::array{i, j};
        }
    }
    return {};
}

CrownFold fold_zone(const SourceAnalysis &a, std::size_t gather) {
    return {a.cranial.head_center, a.cranial.skull_radius, a.frame.canonical_mm(1.25f), gather};
}

// Shorten an inland excursion before building shared jets. The first
// exterior witness cannot be removed by this repair.
void shorten_gather(const SourceAnalysis &a, std::vector<DraftPoint> &knots, std::size_t &join,
                    float clearance) {
    for (int pass = 0; pass < 2; ++pass) {
        const auto prefix = std::span(knots).first(std::min(knots.size(), join + 4));
        const auto fold = near_return(prefix, clearance, fold_zone(a, join));
        if (!fold || (*fold)[0] >= join)
            return;
        const auto lo = (*fold)[0];
        const auto hi = std::min((*fold)[1] + 1, join);
        const auto from = knots[lo].sample.position, to = knots[hi].sample.position;
        if (hi <= lo + 1 || length(to - from) < a.frame.canonical_mm(.4f) || !cavity_clear(a, from, to))
            return;
        knots.erase(knots.begin() + lo + 1, knots.begin() + hi);
        join -= hi - lo - 1;
    }
}

// Close a local gap only inside the compatible 3D support corridor. In a
// fold, the component and normal reject shortcuts onto its opposing sheet.
bool rail_chord(const SourceAnalysis &a, const PathSample &p, const PathSample &q, float reach) {
    if (!cavity_clear(a, p.position, q.position))
        return false;
    if (p.support.face < 0 || q.support.face < 0)
        return source_span_supported(a, p.position, q.position, reach);
    if (a.faces[p.support.face].component != a.faces[q.support.face].component || dot(p.outward, q.outward) < -.35f)
        return false;
    return source_span_supported(a, p.position, q.position, reach, a.faces[p.support.face].component);
}

// Remove short excursions, then cut the remaining corners in physical units.
// If a gap cannot be bridged, the caller can reuse its lane's rooted master.
bool condition_knots(const SourceAnalysis &a, std::vector<DraftPoint> &points,
                     const FiberProfile &profile, bool exterior) {
    const float mm = a.frame.canonical_mm(1);
    auto chord = [&](const DraftPoint &p, const DraftPoint &q) {
        return exterior ? rail_chord(a, p.sample, q.sample, profile.repair_reach)
                        : cavity_clear(a, p.sample.position, q.sample.position);
    };
    for (int pass = 0; pass < 3; ++pass) {
        const auto loop = near_return(points, profile.return_clearance);
        if (!loop)
            break;
        const auto [i, j] = *loop;
        if (!chord(points[i], points[j + 1]))
            return false;
        points.erase(points.begin() + i + 1, points.begin() + j + 1);
    }
    for (int pass = 0; pass < 3; ++pass) {
        bool changed = false;
        for (std::size_t j = 1; j + 1 < points.size(); ++j) {
            const auto left = points[j - 1], current = points[j], right = points[j + 1];
            const auto p = left.sample.position, q = current.sample.position, s = right.sample.position;
            const float bend = turn_cos(p, q, s);
            if (bend >= profile.corner_cos)
                continue;
            const float h0 = length(q - p), h1 = length(s - q);
            const float trim = std::min({.46f * h0, .46f * h1, profile.repair_reach});
            if (std::min(h0, h1) < 3.2f * mm && length(s - p) > .16f * mm &&
                chord(left, right)) {
                points.erase(points.begin() + j--);
                changed = true;
                continue;
            }
            const auto entry = interpolate(current, left, trim / h0);
            const auto exit = interpolate(current, right, trim / h1);
            if (length(exit.sample.position - entry.sample.position) > .12f * mm && chord(entry, exit)) {
                points[j] = entry;
                points.insert(points.begin() + ++j, exit);
                changed = true;
            }
        }
        if (!changed)
            break;
    }
    return points.size() > 1;
}

} // namespace

// Reject a returning *arm*, never a curl by accumulated turn. Require an
// excursion on the upper cap followed by sustained loss of reach. The cut
// is a measured station; no chord is introduced across the open interior.
std::size_t geodesic_detail::crown_return_end(const SourceAnalysis &a, const DraftCurve &c,
                                              std::span<const DraftPoint> path) {
    const auto count = path.size();
    if (count < 7 || c.updo_region > MTG_UPDO_CAP || c.braid_bundle >= 0 || c.authored_shell_entry || c.thin_tier ||
        length(c.plume_width_axis) > .5f || a.scalp.is_explicit || a.explicit_head)
        return count;
    const auto root = path.front().sample.position;
    const auto r = a.cranial.skull_radius;
    const float floor = a.cranial.head_center.z - .04f * r;
    const auto chord = length(path.back().sample.position - root);
    float arc = 0.f, peak = 0.f, retreat = 0.f;
    std::size_t apex = 0;
    for (std::size_t k = 1; k < count; ++k) {
        const auto p = path[k].sample.position;
        if (p.z < floor || length(p - a.cranial.head_center) > 2.65f * r)
            return count;
        const float span = length(p - path[k - 1].sample.position);
        arc += span;
        const auto reach = length(p - root);
        if (reach > peak) {
            peak = reach;
            apex = k;
            retreat = 0.f;
        } else {
            retreat += span;
        }
    }
    // The cap intentionally climbs back toward a mount. Only open a
    // separated descending arm after it has given up most of that climb.
    if (c.updo_region == MTG_UPDO_CAP && (chord > .29f * arc || peak < .65f * r ||
                                          path[apex].sample.position.z - path.back().sample.position.z < .25f * r))
        return count;
    if (peak < .34f * r || arc < 1.05f * r || chord > .45f * arc || apex < 3 || apex + 2 >= count ||
        retreat < .22f * arc || peak - chord < std::max(.095f * r, .10f * peak))
        return count;
    // Keep the bend at the crest, but stop as it starts heading back into
    // the incoming bank. A crest can have several almost equidistant samples.
    return apex + 1;
}

bool geodesic_detail::repair_stream(const SourceAnalysis &a, std::span<const DraftPoint> input, const DraftCurve &curve,
                   const ExteriorLaneLimits &limits, const FiberProfile &profile, std::vector<DraftPoint> &output) {
    const bool keep_shape = profile.ascending_feature || curve.updo_region == MTG_UPDO_CAP;
    const auto range = keep_shape ? ExteriorLaneRange{0, input.size(), false} :
                                    exterior_lane_range(limits, input, curve.pin.triangle >= 0);
    auto sample_at = [&](std::size_t j) {
        auto point = input[range.first + (range.reverse ? range.count - 1 - j : j)];
        if (range.count != input.size() || range.reverse) {
            // Preserve the root-to-tip radius profile when redirecting the path.
            const float station = float(j) * float(input.size() - 1) / float(range.count - 1);
            const auto i = std::min(std::size_t(station), input.size() - 2);
            point.radius = std::lerp(input[i].radius, input[i + 1].radius, station - float(i));
        }
        return point;
    };
    output.assign(1, sample_at(0));
    const float mm = a.frame.canonical_mm(1);
    for (std::size_t j = 1; j < range.count; ++j) {
        const auto previous = output.back();
        const auto next = sample_at(j);
        const float gap = length(next.sample.position - previous.sample.position);
        if (gap < .14f * mm)
            continue;
        if (!profile.scalp_fill && !profile.stem && output.size() >= 4 && previous.sample.support.face >= 0 &&
            next.sample.support.face >= 0) {
            const auto incoming = previous.sample.position - output[output.size() - 2].sample.position;
            const bool changes_lock = a.faces[previous.sample.support.face].component !=
                                      a.faces[next.sample.support.face].component;
            if ((changes_lock || gap > 9.f * mm) && dot(incoming, next.sample.position - previous.sample.position) < 0 &&
                !rail_chord(a, previous.sample, next.sample, 3.f * mm)) {
                output.back().radius = input.back().radius;
                return true;
            }
        }
        if (profile.scalp_fill ? scalp_approach_supported(a, previous.sample.position, next.sample.position) :
            (supported_chord(a, previous.sample, next.sample, 1.1f * mm) ||
             rail_chord(a, previous.sample, next.sample, profile.repair_reach))) {
            output.push_back(next);
            continue;
        }
        if (profile.scalp_fill) {
            return output.size() >= 5 && condition_knots(a, output, profile, false);
        }
        const auto count = output.size();
        if (!append_surface(a, previous, next, 3, output)) {
            output.resize(count);
            // Prefer a local reroute to losing the full lane. Do not bridge an
            // entire disjoint lock if several consecutive witnesses fail.
            if (profile.stem || gap > .18f * a.cranial.skull_radius)
                return false;
        }
    }
    if (output.size() < 2 || length(output.back().sample.position - sample_at(range.count - 1).sample.position) >
        profile.repair_reach || !condition_knots(a, output, profile, !profile.scalp_fill))
        return false;
    // The lining of a mounted piece can intersect the offset cap fibers at
    // a crossing. Reseat only obstructed spans against their own source
    // faces, fading over neighboring stations. fit_fiber still certifies the
    // adjusted curve against the cavity, the scalp and the source envelope.
    if (curve.updo_region == MTG_UPDO_CAP && !profile.scalp_fill && !a.scalp.is_explicit && !a.explicit_head) {
        const float window = 20.f * mm;
        for (std::size_t j = 1; j < output.size(); ++j) {
            const auto p = output[j - 1].sample.position, q = output[j].sample.position;
            if (!crosses_cavity(a, p, q))
                continue;
            const auto mid = mix(p, q, .5f);
            for (auto &pt : output) {
                auto &sample = pt.sample;
                const float weight = smooth(1.f - length(sample.position - mid) / window);
                if (weight == 0.f || sample.support.face < 0)
                    continue;
                const float depth = dot(position(a, sample.support) - sample.position, sample.outward);
                sample.position = sample.position + sample.outward * (weight * std::clamp(depth + .9f * mm, 0.f, 3.f * mm));
            }
        }
    }
    const auto end = curve.updo_region < 0 ? crown_return_end(a, curve, output) : output.size();
    if (end < output.size()) {
        const float tip = output.back().radius;
        output.resize(end);
        output.back().radius = tip;
    }
    return true;
}

namespace {

bool compact_authored_entry(const SourceAnalysis &a, ScalpPin pin, RootedFiber &fiber);

bool fiber_edit_span(const SourceAnalysis &a, const PathSample &from, const PathSample &to,
                     bool inland, bool root_bed);

// Keep a fitted exterior sample on its measured sheet. The support sample
// retains its original face and normal, including on the back of a blade.
bool seat_fitted_sample(const SourceAnalysis &a, std::span<const DraftPoint> prefix, DraftPoint &sample,
                        bool *used_prev_prev = nullptr) {
    const auto &previous = prefix.back().sample;
    const auto &current = sample.sample;
    if (current.support.face < 0)
        return false;
    const float mm = a.frame.scene_mm(1.f);
    const auto component = a.faces[current.support.face].component;
    const auto delta = current.position - previous.position;
    const auto mid = previous.position + delta * .5f;
    const auto normal = unit(previous.outward + current.outward);
    const SurfaceFilter filter{normal, .35f, component};
    const float reach = std::min(3.5f * mm, a.frame.canonical_mm(4.5f));
    if (has_exterior_within(a, mid, reach, filter))
        return length(delta) <= 2.f * a.frame.canonical_mm(4.5f);
    const auto wall = nearest_exterior(a, mid, 7.f * mm, filter);
    if (!wall)
        return false;
    if (used_prev_prev)
        *used_prev_prev = true;
    auto candidate = current;
    // Move only the new point. The fitted anchor and the earlier stations
    // are shared with the same cranial route.
    const auto toward = unit(wall->position - mid);
    const float step = std::min(3.5f * mm, 2.f * (wall->distance - 2.6f * mm));
    for (float scale : {1.f, .5f}) {
        candidate.position = current.position + toward * (step * scale);
        if (prefix.size() > 1 && turn_cos(prefix[prefix.size() - 2].sample.position,
                                          previous.position, candidate.position) < .55f)
            continue;
        if (fiber_edit_span(a, previous, candidate, false, false)) {
            sample.sample = candidate;
            return false;
        }
    }
    return false;
}

std::optional<SurfaceHit> crown_skin_at(const SourceAnalysis &a, float x, float y) {
    const auto &bounds = a.scalp.bvh.nodes.front().bounds;
    const float padding = .01f * a.cranial.skull_radius;
    return ray_cast(a.scalp.mesh, a.scalp.bvh, {x, y, bounds.max.z + padding}, {0.f, 0.f, -1.f},
                    bounds.max.z - bounds.min.z + 2.f * padding);
}

struct CrownArch {
    Vec3f first, last; // Bezier handles of the convex launch, in canonical space.
};

// Invariant exterior-tail cache scoped to a single root_on_route() call.
// For a given (exterior, profile, tight), every segment j >= join + 2 produces
// identical quintic samples, BVH support checks, and tail-vs-tail self-return
// checks across all launch/core/narrow_takeoff retries.
struct ExteriorTailSlot {
    enum class State : std::uint8_t { empty, valid, invalid_independent, uncacheable };
    State state{State::empty};
    Vec3f anchor_pos{};
    std::vector<DraftPoint> points;
};

struct ExteriorTailCache {
    const DraftPoint *ext_data{};
    std::size_t ext_size{};
    Vec3f ext_front{}, ext_second{}, ext_back{};
    ExteriorTailSlot slots[2]; // 0 = tight=false, 1 = tight=true

    // Retries can revisit an identical inland chord after the prefix or
    // tightness changes. Cache only the pure surface queries for this route.
    struct Chord {
        std::array<std::uint32_t, 3> from, to;
        bool supported;
    };
    std::array<Chord, 32> chords;
    std::uint32_t occupied{};

    void reset(std::span<const DraftPoint> exterior) {
        occupied = 0;
        ext_data = exterior.data();
        ext_size = exterior.size();
        ext_front = exterior.empty() ? Vec3f{} : exterior.front().sample.position;
        ext_second = exterior.size() > 1 ? exterior[1].sample.position : Vec3f{};
        ext_back = exterior.empty() ? Vec3f{} : exterior.back().sample.position;
        for (auto &s : slots) {
            s.state = ExteriorTailSlot::State::empty;
            s.points.clear();
        }
    }

    bool matches(std::span<const DraftPoint> knots, std::size_t join) const noexcept {
        if (!ext_data || ext_size < 4 || knots.size() < join + ext_size)
            return false;
        if (knots.size() - join != ext_size)
            return false;
        const auto p0 = knots[join].sample.position;
        const auto p1 = knots[join + 1].sample.position;
        const auto pb = knots.back().sample.position;
        return p0.x == ext_front.x && p0.y == ext_front.y && p0.z == ext_front.z &&
               p1.x == ext_second.x && p1.y == ext_second.y && p1.z == ext_second.z &&
               pb.x == ext_back.x && pb.y == ext_back.y && pb.z == ext_back.z;
    }
};

struct PrefixSegState {
    std::size_t pt_size{};
    float highest{}, dip{}, farthest{};
    bool check_skin{};
};

struct InlandPrefixMemo {
    bool valid{};
    ScalpPin pin{};
    bool tight{};
    float bank_side{};
    std::vector<DraftPoint> saved_knots;
    std::vector<DraftPoint> saved_points;
    std::vector<PrefixSegState> seg_states; // 1-indexed by segment j (seg_states[j] = state after segment j)
    std::size_t validated_j{};
    std::size_t failed_j{};

    void clear() {
        valid = false;
        saved_knots.clear();
        saved_points.clear();
        seg_states.clear();
        validated_j = 0;
        failed_j = 0;
    }

    static bool same_knot(const DraftPoint &a, const DraftPoint &b) noexcept {
        return a.sample.position.x == b.sample.position.x &&
               a.sample.position.y == b.sample.position.y &&
               a.sample.position.z == b.sample.position.z &&
               a.sample.outward.x == b.sample.outward.x &&
               a.sample.outward.y == b.sample.outward.y &&
               a.sample.outward.z == b.sample.outward.z &&
               a.sample.support.face == b.sample.support.face &&
               a.radius == b.radius &&
               a.volume_depth == b.volume_depth;
    }

    bool same_key(const ScalpPin &p, bool t, float bs) const noexcept {
        return valid &&
               pin.triangle == p.triangle &&
               pin.barycentric.x == p.barycentric.x &&
               pin.barycentric.y == p.barycentric.y &&
               pin.barycentric.z == p.barycentric.z &&
               tight == t && bank_side == bs;
    }
};

thread_local ExteriorTailCache tls_tail_cache;
thread_local InlandPrefixMemo tls_prefix_memo;
thread_local bool tls_tail_cache_active = false;

struct ExteriorTailGuard {
    bool prev_active;
    explicit ExteriorTailGuard(std::span<const DraftPoint> exterior) : prev_active(tls_tail_cache_active) {
        if (!prev_active) {
            tls_tail_cache.reset(exterior);
            tls_prefix_memo.clear();
            tls_tail_cache_active = true;
        }
    }
    ~ExteriorTailGuard() { tls_tail_cache_active = prev_active; }
};

// A single quintic fit uses shared tangent and curvature jets, including at
// the exterior join. Jets are in length units. The arc table controls sampling
// density independently of the spacing of the incoming support witnesses.
bool scalp_to_roof_supported(const SourceAnalysis &a, Vec3f p) {
    if (a.scalp.is_explicit)
        return false;
    const auto h = a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    const auto rel = p - h;
    if (rel.x <= .55f * r || rel.z <= .35f * r || std::abs(rel.y) >= .70f * r)
        return false;
    const auto radial = unit(rel);
    const float reach = .48f * r;
    const auto roof = ray_cast(a.mesh, a.exterior_bvh, p, radial, reach);
    if (!roof || dot(roof->normal, radial) <= .20f)
        return false;
    const auto bed = ray_cast(a.scalp.mesh, a.scalp.bvh, p, radial * -1.f, reach);
    return bed && dot(bed->normal, radial) > .20f;
}

bool launch_chord_supported(const SourceAnalysis &a, Vec3f from, Vec3f to) {
    const auto test = [&] {
        return cavity_clear(a, from, to) &&
               (scalp_approach_supported(a, from, to, false) || scalp_to_roof_supported(a, mix(from, to, .5f)));
    };
    if (!tls_tail_cache_active)
        return test();
    using Bits = std::array<std::uint32_t, 3>;
    const auto p = std::bit_cast<Bits>(from), q = std::bit_cast<Bits>(to);
    const unsigned slot = ((p[0] ^ q[1] ^ p[2]) * 2654435761u) >> 27;
    const auto bit = std::uint32_t{1} << slot;
    auto &cache = tls_tail_cache;
    auto &entry = cache.chords[slot];
    if ((cache.occupied & bit) && entry.from == p && entry.to == q)
        return entry.supported;
    entry = {p, q, test()};
    cache.occupied |= bit;
    return entry.supported;
}

bool fit_fiber(const SourceAnalysis &a, ScalpPin pin, std::span<const DraftPoint> knots,
               std::size_t join, const FiberProfile &profile, RootedFiber &fiber, bool tight = false,
               const CrownArch *arch = nullptr, bool shell_entry = false) {
    fiber.authored_shell_entry = 0;
    const float mm = a.frame.canonical_mm(1);
    const float step = std::max(3.6f * mm, .039f * a.cranial.skull_radius);
    const auto n = knots.size();
    if (join < 1 || join + 1 >= n)
        return false;
    // Keep projections available to route construction and collision queries.
    // Only a fitted follicle needs a cranial seat; a failed lane can still graft.
    if (a.scalp.is_explicit && !cranial_follicle(a, knots.front().sample.position))
        return false;
    const bool can_use_tail = tls_tail_cache_active && !arch && !shell_entry &&
                              !profile.stem && !profile.scalp_fill &&
                              tls_tail_cache.matches(knots, join);
    ExteriorTailSlot *tail_slot = can_use_tail ? &tls_tail_cache.slots[tight ? 1 : 0] : nullptr;
    if (tail_slot && tail_slot->state == ExteriorTailSlot::State::invalid_independent)
        return false;
    const auto &part = a.parting;
    const float bank_side = std::copysign(1.f, part.distance(knots[join].sample.position));
    const bool can_use_prefix = tls_tail_cache_active && !arch && !shell_entry && join >= 2;
    const bool prefix_same_key = can_use_prefix && tls_prefix_memo.same_key(pin, tight, bank_side);
    std::size_t prefix_match_L = 0;
    if (prefix_same_key) {
        const std::size_t lim = std::min(join + 1, tls_prefix_memo.saved_knots.size());
        while (prefix_match_L < lim && InlandPrefixMemo::same_knot(knots[prefix_match_L], tls_prefix_memo.saved_knots[prefix_match_L]))
            ++prefix_match_L;
        if (tls_prefix_memo.failed_j > 0 && tls_prefix_memo.failed_j < join && tls_prefix_memo.failed_j + 2 <= prefix_match_L)
            return false;
    }
    thread_local std::vector<float> chord;
    thread_local std::vector<FollicleJet> jets;
    chord.resize(n);
    jets.resize(n);
    for (std::size_t j = 0; j < n; ++j) {
        jets[j].position = knots[j].sample.position;
        if (j) {
            chord[j] = length(jets[j].position - jets[j - 1].position);
            if (chord[j] < .055f * mm)
                return false;
        }
    }
    const auto normal = scalp_normal(a, pin);
    const auto root = knots.front().sample.position;
    const float root_distance = part.distance(root);
    const float scene_mm = a.frame.scene_mm(1.f);
    const bool valley = !profile.ascending_feature && normal.z > .46f && on_part(a, root) &&
                        std::abs(root_distance) < 7.f * scene_mm;
    if (valley && !arch && dot(unit(knots[1].sample.position - root), normal) < .91f)
        return false;
    // Validate every chord above, but only differentiate segments actually
    // visited. A failed launch or a cached tail need not fit the distal rail.
    const auto prepare_jet = [&](std::size_t j) {
        const auto p = jets[j].position;
        const auto left = j ? (p - jets[j - 1].position) * (1.f / chord[j]) : Vec3f{};
        const auto right = j + 1 < n ? (jets[j + 1].position - p) * (1.f / chord[j + 1]) : Vec3f{};
        auto tangent = unit(left + right);
        if (!j)
            tangent = unit(right + normal * (profile.ascending_feature || a.scalp.is_explicit || a.explicit_head ? .50f :
                std::clamp(.26f - dot(right, normal), 0.f, .32f)));
        jets[j].tangent = tangent * (tight ? .32f : .83f);
        if (j && j + 1 < n) {
            const auto turn = right - left;
            const auto curvature = (turn - tangent * dot(turn, tangent)) * (2.f / (chord[j] + chord[j + 1]));
            const float limit = .75f / std::max(chord[j], chord[j + 1]);
            jets[j].curvature = curvature * std::min(tight ? .24f : 1.f, limit / std::max(length(curvature), 1e-12f));
        } else {
            jets[j].curvature = {};
        }
    };
    if (arch) {
        // A quintic with these endpoint derivatives reproduces the single
        // cubic exactly. The exterior shares the same tangent and curvature.
        const auto p = jets[0].position, q = jets[1].position;
        const float h = chord[1];
        jets[0].tangent = (arch->first - p) * (3.f / h);
        jets[0].curvature = (arch->last - arch->first * 2.f + p) * (6.f / (h * h));
        jets[1].tangent = (q - arch->last) * (3.f / h);
        jets[1].curvature = (q - arch->last * 2.f + arch->first) * (6.f / (h * h));
    }
    auto &points = fiber.points;
    points.assign(1, knots.front());
    const float r = a.cranial.skull_radius;
    const float crown_z = (a.scalp.is_explicit ? a.source_crown_roof_z : a.scalp.bvh.nodes.front().bounds.max.z) - .28f * r;
    const float return_height = .17f * r;
    float highest = points.front().sample.position.z;
    float dip = highest;
    bool check_skin = !profile.stem && on_part(a, root) && std::abs(root_distance) < 9.f * scene_mm;
    float farthest = std::max(0.f, bank_side * root_distance);
    bool used_cached_tail = false;
    std::size_t cached_tail_start = 0;
    std::size_t start_j = 1;
    bool record_prefix = false;
    if (can_use_prefix) {
        if (prefix_same_key) {
            const std::size_t L = prefix_match_L;
            const std::size_t replay_j = (L >= 2 && join >= 2)
                ? std::min({tls_prefix_memo.validated_j, L - 2, join - 1})
                : std::size_t(0);
            if (replay_j >= 1) {
                const auto &st = tls_prefix_memo.seg_states[replay_j];
                points.assign(tls_prefix_memo.saved_points.begin(),
                              tls_prefix_memo.saved_points.begin() + static_cast<std::ptrdiff_t>(st.pt_size));
                highest = st.highest;
                dip = st.dip;
                check_skin = st.check_skin;
                farthest = st.farthest;
                start_j = replay_j + 1;
            }
            if (join > tls_prefix_memo.validated_j + 1 && replay_j < join - 1 && tls_prefix_memo.failed_j == 0)
                record_prefix = true;
        } else {
            record_prefix = true;
        }
        if (record_prefix) {
            tls_prefix_memo.valid = true;
            tls_prefix_memo.pin = pin;
            tls_prefix_memo.tight = tight;
            tls_prefix_memo.bank_side = bank_side;
            tls_prefix_memo.saved_knots.assign(knots.begin(), knots.begin() + static_cast<std::ptrdiff_t>(join + 1));
            tls_prefix_memo.saved_points.clear();
            tls_prefix_memo.seg_states.resize(join);
            tls_prefix_memo.validated_j = start_j - 1;
            tls_prefix_memo.failed_j = 0;
        }
    }
    auto fail_at = [&](std::size_t fj) -> bool {
        if (record_prefix && fj < join) {
            tls_prefix_memo.failed_j = fj;
            if (tls_prefix_memo.validated_j > 0) {
                const auto sz = tls_prefix_memo.seg_states[tls_prefix_memo.validated_j].pt_size;
                tls_prefix_memo.saved_points.assign(points.begin(), points.begin() + static_cast<std::ptrdiff_t>(sz));
            }
        }
        return false;
    };
    if (!arch)
        prepare_jet(start_j - 1);
    for (std::size_t j = start_j; j < n; ++j) {
        if (tail_slot && j == join + 2 && !check_skin) {
            const auto anchor = points.back().sample.position;
            const auto expected_anchor = knots[join + 1].sample.position;
            const bool anchor_exact = (anchor.x == expected_anchor.x && anchor.y == expected_anchor.y &&
                                       anchor.z == expected_anchor.z);
            if (anchor_exact && tail_slot->state == ExteriorTailSlot::State::valid) {
                if (!tail_slot->points.empty()) {
                    const auto &p0 = tail_slot->points.front().sample.position;
                    if (points.size() > 1 && turn_cos(points[points.size() - 2].sample.position, anchor, p0) <= .025f)
                        return false;
                    if (!profile.ascending_feature) {
                        for (const auto &tp : tail_slot->points) {
                            const auto p = tp.sample.position;
                            if (highest - dip > return_height && p.z > crown_z && p.z - dip > return_height)
                                return false;
                            if (p.z > highest) {
                                highest = p.z;
                                dip = p.z;
                            } else {
                                dip = std::min(dip, p.z);
                            }
                        }
                    }
                    cached_tail_start = points.size() - 1;
                    points.insert(points.end(), tail_slot->points.begin(), tail_slot->points.end());
                }
                used_cached_tail = true;
                break;
            }
            if (anchor_exact && tail_slot->state == ExteriorTailSlot::State::empty) {
                // Build the invariant exterior tail once and self-certify tail-vs-tail near_return.
                const std::size_t tail_begin_idx = points.size();
                bool first_step_depended = false;
                bool tail_ok = true;
                std::size_t fail_j = 0;
                for (std::size_t tj = join + 2; tj < n && tail_ok; ++tj) {
                    prepare_jet(tj);
                    constexpr int resolution = 8;
                    std::array<float, resolution + 1> arc{};
                    auto previous = jets[tj - 1].position;
                    for (int q = 1; q <= resolution; ++q) {
                        const auto p = follicle_section(jets[tj - 1], jets[tj], chord[tj], float(q) / resolution);
                        arc[q] = arc[q - 1] + length(p - previous);
                        previous = p;
                    }
                    const auto direction = unit(jets[tj].position - jets[tj - 1].position);
                    const bool bent = dot(unit(jets[tj - 1].tangent), direction) < .84f ||
                                      dot(unit(jets[tj].tangent), direction) < .84f;
                    const int minimum = bent ? 3 : (tj + 1 == n ? 2 : 1);
                    const float spacing = 1.65f * step;
                    const int steps = std::max(minimum, int(std::ceil(arc.back() / spacing)));
                    int hi = 1;
                    for (int q = 1; q <= steps; ++q) {
                        const float distance = arc.back() * float(q) / steps;
                        while (hi < resolution && arc[hi] < distance)
                            ++hi;
                        const float t = q == steps ? 1.f : (float(hi - 1) + (distance - arc[hi - 1]) /
                            std::max(1e-12f, arc[hi] - arc[hi - 1])) / resolution;
                        auto point = interpolate(knots[tj - 1], knots[tj], t);
                        point.sample.position = q == steps ? jets[tj].position : follicle_section(jets[tj - 1], jets[tj], chord[tj], t);
                        bool used_pp = false;
                        const bool supported_short_span = (tj + 1 < n || q < steps) &&
                            seat_fitted_sample(a, points, point, (tj == join + 2 && q == 1) ? &used_pp : nullptr);
                        if (used_pp)
                            first_step_depended = true;
                        const auto p = point.sample.position, last = points.back().sample.position;
                        if (length(p - last) <= .012f * mm) {
                            tail_ok = false; fail_j = tj; break;
                        }
                        if (points.size() > 1 && turn_cos(points[points.size() - 2].sample.position, last, p) <= .025f) {
                            if (tj == join + 2 && q == 1)
                                first_step_depended = true;
                            tail_ok = false; fail_j = tj; break;
                        }
                        if (q < steps && length(p - mix(jets[tj - 1].position, jets[tj].position, t)) > profile.repair_reach) {
                            tail_ok = false; fail_j = tj; break;
                        }
                        if (!cavity_clear(a, last, p)) {
                            tail_ok = false; fail_j = tj; break;
                        }
                        const auto face = point.sample.support.face;
                        const auto component = face >= 0 ? a.faces[face].component : invalid_id;
                        if (!supported_short_span && !source_span_supported(a, last, p, 4.5f * mm, component)) {
                            tail_ok = false; fail_j = tj; break;
                        }
                        points.push_back(point);
                    }
                }
                if (tail_ok && !first_step_depended) {
                    const auto tail_span = std::span(points).subspan(tail_begin_idx - 1);
                    if (near_return(tail_span, profile.return_clearance).has_value()) {
                        tail_slot->state = ExteriorTailSlot::State::invalid_independent;
                        return false;
                    }
                    tail_slot->anchor_pos = anchor;
                    tail_slot->points.assign(points.begin() + tail_begin_idx, points.end());
                    tail_slot->state = ExteriorTailSlot::State::valid;
                    // Replay highest/dip check over the freshly generated tail points.
                    if (!profile.ascending_feature) {
                        for (const auto &tp : tail_slot->points) {
                            const auto p = tp.sample.position;
                            if (highest - dip > return_height && p.z > crown_z && p.z - dip > return_height)
                                return false;
                            if (p.z > highest) {
                                highest = p.z;
                                dip = p.z;
                            } else {
                                dip = std::min(dip, p.z);
                            }
                        }
                    }
                    cached_tail_start = tail_begin_idx - 1;
                    used_cached_tail = true;
                    break;
                }
                if (!tail_ok) {
                    if (!first_step_depended && fail_j >= join + 3)
                        tail_slot->state = ExteriorTailSlot::State::invalid_independent;
                    else
                        tail_slot->state = ExteriorTailSlot::State::uncacheable;
                    return false;
                }
                // first_step_depended was true, tail succeeded — mark uncacheable and finish highest/dip check.
                tail_slot->state = ExteriorTailSlot::State::uncacheable;
                if (!profile.ascending_feature) {
                    for (std::size_t idx = tail_begin_idx; idx < points.size(); ++idx) {
                        const auto p = points[idx].sample.position;
                        if (highest - dip > return_height && p.z > crown_z && p.z - dip > return_height)
                            return false;
                        if (p.z > highest) {
                            highest = p.z;
                            dip = p.z;
                        } else {
                            dip = std::min(dip, p.z);
                        }
                    }
                }
                break;
            }
        }
        if (!arch || j > 1)
            prepare_jet(j);
        constexpr int resolution = 8;
        std::array<float, resolution + 1> arc{};
        auto previous = jets[j - 1].position;
        for (int q = 1; q <= resolution; ++q) {
            const auto p = follicle_section(jets[j - 1], jets[j], chord[j], float(q) / resolution);
            arc[q] = arc[q - 1] + length(p - previous);
            previous = p;
        }
        const auto direction = unit(jets[j].position - jets[j - 1].position);
        const bool bent = dot(unit(jets[j - 1].tangent), direction) < .84f ||
                          dot(unit(jets[j].tangent), direction) < .84f;
        const int minimum = bent ? 3 : (j == join || j + 1 == n ? 2 : 1);
        const bool gap_span = shell_entry && j == 1;
        const float spacing = arch && j <= join && !gap_span ? 2.2f * scene_mm : j <= join ? step : 1.65f * step;
        const int steps = gap_span ? std::clamp(int(std::ceil(arc.back() / (.16f * r))), 3, 6) :
            std::max(minimum, int(std::ceil(arc.back() / spacing)));
        int hi = 1;
        for (int q = 1; q <= steps; ++q) {
            const float distance = arc.back() * float(q) / steps;
            while (hi < resolution && arc[hi] < distance)
                ++hi;
            const float t = q == steps ? 1.f : (float(hi - 1) + (distance - arc[hi - 1]) /
                std::max(1e-12f, arc[hi] - arc[hi - 1])) / resolution;
            auto point = interpolate(knots[j - 1], knots[j], t);
            point.sample.position = q == steps ? jets[j].position : follicle_section(jets[j - 1], jets[j], chord[j], t);
            const bool supported_short_span = j > join && (j + 1 < n || q < steps) &&
                !profile.stem && !profile.scalp_fill && seat_fitted_sample(a, points, point);
            const auto p = point.sample.position, last = points.back().sample.position;
            if (length(p - last) <= .012f * mm)
                return fail_at(j);
            if (valley && points.size() == 1 && dot(unit(p - root), normal) < .90f)
                return fail_at(j);
            if (check_skin) {
                // A follicle bordering the part cannot use the hidden interior
                // channel. Test the curved launch against the actual scalp.
                const auto skin = crown_skin_at(a, p.x, p.y);
                if (skin && p.z < skin->position.z - .30f * scene_mm)
                    return fail_at(j);
                check_skin = bank_side * (part.distance(p) - root_distance) < 8.f * scene_mm;
            }
            if (!profile.ascending_feature) {
                if (highest - dip > return_height && p.z > crown_z && p.z - dip > return_height)
                    return fail_at(j);
                if (p.z > highest) {
                    highest = p.z;
                    dip = p.z;
                } else
                    dip = std::min(dip, p.z);
            }
            const auto mid = mix(last, p, .5f);
            // The part separates the flow above the recessed cap. Allow
            // overlapping follicles in the valley and keep buried routes out
            // of this test. Block only a visible return across a settled bank.
            if (!profile.ascending_feature && j <= join && on_part(a, mid) &&
                std::abs(part.distance(mid)) < .31f * r) {
                const auto skin = crown_skin_at(a, mid.x, mid.y);
                if (!skin || mid.z > skin->position.z + 1.8f * scene_mm) {
                    const float across = bank_side * part.distance(p);
                    if (across < -3.7f * scene_mm || across < farthest - 6.8f * scene_mm)
                        return fail_at(j);
                    farthest = std::max(farthest, across);
                }
            }
            if (points.size() > 1 && turn_cos(points[points.size() - 2].sample.position, last, p) <= .025f)
                return fail_at(j);
            if (j > join && q < steps && length(p - mix(jets[j - 1].position, jets[j].position, t)) >
                profile.repair_reach)
                return false;
            if (j > join && !profile.scalp_fill) {
                if (!cavity_clear(a, last, p))
                    return fail_at(j);
                const auto face = point.sample.support.face;
                const auto component = face >= 0 ? a.faces[face].component : invalid_id;
                if (!supported_short_span && !source_span_supported(a, last, p, 4.5f * mm, component))
                    return false;
            } else if (!gap_span && !launch_chord_supported(a, last, p)) {
                return fail_at(j);
            }
            if (j <= join && q < steps)
                point.sample.support = {};
            points.push_back(point);
        }
        if (gap_span) {
            if (!authored_root_prefix_supported(a, pin, points))
                return false;
            fiber.authored_shell_entry = std::uint32_t(points.size() - 1);
        }
        if (record_prefix && j < join) {
            tls_prefix_memo.seg_states[j] = {points.size(), highest, dip, farthest, check_skin};
            tls_prefix_memo.validated_j = j;
            if (j + 1 == join) {
                tls_prefix_memo.saved_points.assign(points.begin(), points.end());
            }
        }
        if (j == join) {
            // Both ordinary gathers and authored gap entries pass here, before
            // a master is committed or a follower can bypass its donor.
            if (a.scalp.is_explicit && !supported_lower_launch(a, points))
                return false;
            fiber.gather = fiber.surface_rail_start = std::uint32_t(points.size() - 1);
        }
    }
    return !near_return(points, profile.return_clearance, fold_zone(a, fiber.gather),
                        used_cached_tail ? cached_tail_start : std::numeric_limits<std::size_t>::max());
}

std::optional<ScalpPin> radial_pin(const SourceAnalysis &a, Vec3f direction, const ScalpPin *anchor = nullptr) {
    if (a.scalp.is_explicit) {
        // A radial half-line can hit a different island or the underside.
        // Use the already seated station's radius as the local seed scale.
        const auto origin = a.cranial.head_center;
        const auto radius = length(scalp_pin_position(a.scalp, *anchor) - origin);
        return region_pin(a, origin + direction * radius, .18f * a.cranial.skull_radius, {}, anchor);
    }
    const auto hit = ray_cast(a.scalp.mesh, a.scalp.bvh, a.cranial.head_center, direction,
                              2.5f * a.cranial.skull_radius);
    if (!hit)
        return {};
    const auto face = hit->ref.face;
    const auto w = hit->ref.barycentric;
    const auto tri = a.scalp.mesh.triangles[face];
    const auto &uv = a.scalp.vertex_uv;
    return ScalpPin{face, w, {uv[tri[0]].x * w.x + uv[tri[1]].x * w.y + uv[tri[2]].x * w.z,
                              uv[tri[0]].y * w.x + uv[tri[1]].y * w.y + uv[tri[2]].y * w.z}};
}

// Fit the hidden approach into a measured entry without changing shaft routing.
bool grow_authored_entry(const SourceAnalysis &a, ScalpPin pin, std::span<const Vec3f> core,
                         std::span<const DraftPoint> exterior, const FiberProfile &profile, RootedFiber &fiber) {
    if (!a.scalp.is_explicit || profile.scalp_fill)
        return false;
    const auto root = scalp_pin_position(a.scalp, pin);
    const auto tri = a.scalp.mesh.triangles[pin.triangle];
    const auto &vertices = a.scalp.mesh.vertices;
    const auto normal = unit(cross(vertices[tri[1]] - vertices[tri[0]], vertices[tri[2]] - vertices[tri[0]]));
    const float mm = a.frame.canonical_mm(1.f);
    const auto &front = exterior.front();
    const auto try_entry = [&](std::span<const Vec3f> rail) {
        auto entry = front.sample;
        if (!rail.empty()) {
            if (front.sample.support.face < 0)
                return false;
            const auto point = rail.front();
            const auto component = a.faces[front.sample.support.face].component;
            const auto witness = nearest_exterior(a, point,
                std::min(.085f * a.cranial.skull_radius, a.frame.scene_mm(7.f)), {{}, -1.f, component});
            if (!witness)
                return false;
            entry = {point, witness->normal, witness->ref};
        }
        if ((cavity_clear(a, root, entry.position) && scalp_approach_supported(a, root, entry.position, false)) ||
            !authored_root_entry_supported(a, pin, entry))
            return false;
        thread_local std::vector<DraftPoint> knots;
        knots.clear();
        knots.reserve(exterior.size() + rail.size() + 1);
        knots.push_back({{root, normal, {}}, front.radius, front.volume_depth});
        if (!rail.empty()) {
            knots.push_back({entry, front.radius, front.volume_depth});
            for (const auto p : rail.subspan(1))
                if (length(p - knots.back().sample.position) > .20f * mm)
                    knots.push_back({{p, entry.outward, {}}, front.radius, front.volume_depth});
            while (knots.size() > 2 && length(knots.back().sample.position - front.sample.position) < .55f * mm)
                knots.pop_back();
            if (length(entry.position - front.sample.position) < .55f * mm) {
                knots.resize(1);
            }
        }
        const auto join = knots.size();
        knots.insert(knots.end(), exterior.begin(), exterior.end());
        const auto chord = knots[1].sample.position - root;
        const float span = length(chord);
        const auto axis = unit(chord);
        const auto next = unit(knots[2].sample.position - knots[1].sample.position);
        const auto launch = unit(normal + axis * .48f);
        const auto exit = unit(axis * 1.05f + next);
        // Keep the hidden leg near the proven outward column, then turn
        // into the source tangent at the actual entry, below the exterior.
        for (const float scale : {1.f, .68f, .43f}) {
            const auto arch = CrownArch{root + launch * (span * .33f * scale),
                                       knots[1].sample.position - exit * (span * .28f * scale)};
            if (fit_fiber(a, pin, knots, join, profile, fiber, true, &arch, true) &&
                compact_authored_entry(a, pin, fiber))
                return true;
        }
        return false;
    };
    return try_entry({}) || (!core.empty() && try_entry(core));
}

// The ordinary tributary follows the scalp by radial projection, with a
// crown lift graded by layer and relaxed near temples and measured ties.
bool grow_rooted(const SourceAnalysis &a, const DraftCurve &curve, ScalpPin pin, ScalpPin landing,
                 std::span<const Vec3f> core, std::span<const DraftPoint> exterior,
                 const FiberProfile &profile, RootedFiber &fiber, bool channel = false) {
    const auto root = scalp_pin_position(a.scalp, pin);
    const auto normal = scalp_normal(a, pin);
    const auto &front = exterior.front();
    const auto target = scalp_pin_position(a.scalp, landing);
    const float r = a.cranial.skull_radius, mm = a.frame.canonical_mm(1);
    const auto h = a.cranial.head_center;
    const float travel = length(target - root);
    if (crosses_part(a, root, target))
        return false;
    if (a.scalp.is_explicit && grow_authored_entry(a, pin, core, exterior, profile, fiber))
        return true;
    const float layer = std::clamp(front.volume_depth, 0.f, 1.f);
    const float loft = std::min(.106f * r, (4.2f + 4.1f * layer) * mm) *
        std::lerp(.53f, 1.f, smooth((normal.z - .12f) / .54f)) *
        (.83f + .30f * curve.flyaway_key) * (curve.kind == CurveKind::crown_bridge ? .60f : 1.f);
    thread_local std::vector<DraftPoint> knots;
    knots.clear();
    knots.reserve(exterior.size() + core.size() + 4);
    auto add = [&](Vec3f p, Vec3f outward) {
        if (knots.empty() || length(p - knots.back().sample.position) > .24f * mm)
            knots.push_back({{p, outward, {}}, front.radius, layer});
    };
    add(root, normal);
    if (a.scalp.is_explicit) {
        const auto &mesh = a.scalp.mesh;
        const auto &triangle = mesh.triangles[pin.triangle];
        const auto base = mesh.vertices[triangle[0]];
        const auto launch = unit(cross(mesh.vertices[triangle[1]] - base, mesh.vertices[triangle[2]] - base));
        const auto lift = std::max(.25f * mm, 1.6f * front.radius);
        add(root + launch * lift, launch);
    }
    if (!channel && travel > 2.5f * mm) {
        const auto up = unit(root - h), down = unit(target - h);
        const float peak = std::min((profile.ascending_feature || a.scalp.is_explicit || a.explicit_head ? .38f : .17f) * travel, loft);
        const float end_height = core.empty() ? std::clamp(dot(front.sample.position - target,
                                                               scalp_normal(a, landing)), 0.f, .13f * r) : 0.f;
        for (float u : {.28f, .62f}) {
            const auto foot = radial_pin(a, unit(mix(up, down, u)), &pin);
            const auto surface = foot ? scalp_pin_position(a.scalp, *foot) : mix(root, target, u);
            const auto n = foot ? scalp_normal(a, *foot) : unit(mix(up, down, u));
            const float height = peak * std::sin(std::numbers::pi_v<float> * u) + end_height * u * u * u;
            if (crosses_part(a, root, surface))
                return false;
            add(surface + n * height, n);
        }
    }
    if (channel && travel > .55f * mm) {
        const auto outward = scalp_normal(a, landing);
        add(a.scalp.is_explicit ? target + outward * std::max(.25f * mm, 1.6f * front.radius) : target, outward);
    }
    for (const auto p : core)
        add(p, front.sample.outward);
    while (knots.size() > 1 && length(knots.back().sample.position - front.sample.position) < .55f * mm)
        knots.pop_back();
    // Condition the bend into the measured exterior as part of the same rail.
    // Keep the first authored exterior witness when a tight junction can be
    // rounded on its inbound side.
    auto join = knots.size();
    knots.insert(knots.end(), exterior.begin(), exterior.end());
    for (std::size_t j = 1; j <= join && j + 1 < knots.size(); ++j) {
        const auto left = knots[j - 1], middle = knots[j], right = knots[j + 1];
        if (turn_cos(left.sample.position, middle.sample.position, right.sample.position) > .13f)
            continue;
        const float h0 = length(middle.sample.position - left.sample.position);
        const float h1 = length(right.sample.position - middle.sample.position);
        if (j < join && cavity_clear(a, left.sample.position, right.sample.position)) {
            knots.erase(knots.begin() + j--);
            --join;
        } else {
            const float cut = std::min({.62f * h0, .62f * h1, profile.repair_reach});
            auto before = interpolate(middle, left, cut / h0);
            auto after = interpolate(middle, right, cut / h1);
            if (length(after.sample.position - before.sample.position) < .09f * mm)
                return false;
            knots[j] = before;
            knots.insert(knots.begin() + j + 1, after);
            ++join;
            break;
        }
    }
    shorten_gather(a, knots, join, profile.return_clearance);
    if (fit_fiber(a, pin, knots, join, profile, fiber))
        return true;
    if (channel && fit_fiber(a, pin, knots, join, profile, fiber, true))
        return true;
    if (!channel)
        return false;
    // A crease can admit the measured centerline but not the wider quintic.
    // Route blocked proximal chords through a supported cross section and
    // tighten all jets together so the join still has shared derivatives.
    for (std::size_t j = 1; j <= join; ++j) {
        const auto &p = knots[j - 1].sample;
        const auto &q = knots[j].sample;
        if (cavity_clear(a, p.position, q.position))
            continue;
        const auto bypass = core_bypass(a, p.position, q.position, p.outward);
        if (!bypass)
            return false;
        knots.insert(knots.begin() + j, DraftPoint{{*bypass, p.outward, {}}, front.radius, layer});
        ++join;
        ++j;
    }
    return fit_fiber(a, pin, knots, join, profile, fiber, true);
}

// In a narrow tie, use the actual inland cross section. Test increasingly
// short terminal chords from the same measured channel and keep the first
// route that admits the continuous fit.
std::optional<ScalpPin> narrow_takeoff(const SourceAnalysis &a, const ScalpRoute &route,
                                      std::span<const DraftPoint> exterior, const DraftCurve &curve,
                                      const FiberProfile &profile, RootedFiber &fiber) {
    if (route.core.size() < 2)
        return {};
    if (tls_tail_cache_active && !profile.stem && !profile.scalp_fill &&
        tls_tail_cache.slots[1].state == ExteriorTailSlot::State::invalid_independent)
        return {};
    const float mm = a.frame.canonical_mm(1), r = a.cranial.skull_radius;
    const auto takeoff = route.core[0];
    const auto normal = scalp_normal(a, route.pin);
    const auto advance = route.core[1] - takeoff;
    const auto flow = unit(tangent(advance, normal) + scalp_flow(a, takeoff, normal) * (4.f * mm));
    const auto across = unit(cross(normal, flow));
    const auto gather = std::clamp(.55f * length(advance), .065f * r, .26f * r);
    const auto &front = exterior.front();
    const auto h = a.cranial.head_center;
    thread_local std::vector<DraftPoint> knots;
    knots.clear();
    knots.reserve(route.core.size() + exterior.size() + 4);
    thread_local std::vector<DraftPoint> prefix;
    thread_local std::vector<int> prefix_core_idx;
    thread_local std::vector<std::int8_t> core_clear_cache; // -1=unknown, 0=blocked, 1=clear
    core_clear_cache.assign(route.core.size(), std::int8_t(-1));
    for (float reach : {1.f, .55f, -.55f, 0.f}) {
        const auto seed = takeoff - flow * (reach * gather * (.75f + .55f * curve.density_key)) +
            across * ((2.f * curve.flyaway_key - 1.f) * .48f * gather);
        const auto pin = region_pin(a, seed, .09f * r, {}, &route.pin);
        if (!pin)
            continue;
        const auto root = scalp_pin_position(a.scalp, *pin);
        if (crosses_part(a, root, takeoff))
            continue;
        prefix.clear();
        prefix_core_idx.clear();
        auto push = [&](Vec3f p, Vec3f n, int core_idx = -1) {
            if (prefix.empty() || length(p - prefix.back().sample.position) > .32f * mm) {
                prefix.push_back({{p, n, {}}, front.radius, front.volume_depth});
                prefix_core_idx.push_back(core_idx);
            }
        };
        push(root, scalp_normal(a, *pin));
        const float loft = std::min(.018f * r, .3f * length(advance));
        for (float u : {1.f / 3.f, 2.f / 3.f}) {
            const auto dir = unit(mix(unit(root - h), unit(takeoff - h), u));
            if (const auto foot = radial_pin(a, dir, &*pin)) {
                const auto n = scalp_normal(a, *foot);
                push(scalp_pin_position(a.scalp, *foot) + n * (loft * smooth(u)), n);
            }
        }
        push(takeoff + normal * loft, normal);
        const auto first = prefix.size();
        for (std::size_t j = 1; j < route.core.size(); ++j)
            push(route.core[j], front.sample.outward, static_cast<int>(j));
        // Precompute conservative prefix invariants once per reach for bit-exact locked-fail pruning.
        const float max_gap = std::max(profile.return_clearance, a.frame.canonical_mm(1.25f));
        const bool prefix_clean_return = !near_return(prefix, max_gap, fold_zone(a, prefix.size())).has_value();
        auto make_box = [](Vec3f p, float pad) {
            return std::pair<Vec3f, Vec3f>{{p.x - pad, p.y - pad, p.z - pad}, {p.x + pad, p.y + pad, p.z + pad}};
        };
        auto expand_box = [](std::pair<Vec3f, Vec3f> &b, Vec3f p, float pad) {
            b.first.x = std::min(b.first.x, p.x - pad); b.first.y = std::min(b.first.y, p.y - pad); b.first.z = std::min(b.first.z, p.z - pad);
            b.second.x = std::max(b.second.x, p.x + pad); b.second.y = std::max(b.second.y, p.y + pad); b.second.z = std::max(b.second.z, p.z + pad);
        };
        auto boxes_overlap = [](const std::pair<Vec3f, Vec3f> &u, const std::pair<Vec3f, Vec3f> &v) {
            return u.first.x <= v.second.x && u.second.x >= v.first.x &&
                   u.first.y <= v.second.y && u.second.y >= v.first.y &&
                   u.first.z <= v.second.z && u.second.z >= v.first.z;
        };
        auto ext_box = make_box(front.sample.position, max_gap);
        for (std::size_t ej = 1; ej < std::min<std::size_t>(exterior.size(), 4); ++ej)
            expand_box(ext_box, exterior[ej].sample.position, max_gap);
        const float narrow_bank_side = std::copysign(1.f, a.parting.distance(front.sample.position));
        std::size_t locked_keep_floor = 0; // when >0, any keep >= locked_keep_floor outside locked_fail_box is guaranteed to fail identically
        std::pair<Vec3f, Vec3f> locked_fail_box{};
        for (auto keep = prefix.size(); keep >= first; --keep) {
            const auto last = prefix[keep - 1].sample.position;
            const auto span = length(front.sample.position - last);
            if (span < .12f * mm || span > .62f * r)
                continue;
            if (locked_keep_floor > 0 && keep >= locked_keep_floor) {
                auto seg_box = make_box(last, max_gap);
                expand_box(seg_box, front.sample.position, max_gap);
                if (!boxes_overlap(locked_fail_box, seg_box))
                    continue;
            }
            const int cidx = prefix_core_idx[keep - 1];
            bool clear = false;
            if (cidx >= 0) {
                if (core_clear_cache[cidx] < 0)
                    core_clear_cache[cidx] = cavity_clear(a, last, front.sample.position) ? 1 : 0;
                clear = core_clear_cache[cidx] != 0;
            } else {
                clear = cavity_clear(a, last, front.sample.position);
            }
            if (!clear)
                continue;
            knots.assign(prefix.begin(), prefix.begin() + keep);
            knots.push_back(front);
            if (!condition_knots(a, knots, profile, false))
                continue;
            auto join = knots.size() - 1;
            knots.insert(knots.end(), exterior.begin() + 1, exterior.end());
            shorten_gather(a, knots, join, profile.return_clearance);
            if (fit_fiber(a, *pin, knots, join, profile, fiber, true))
                return pin;
            if (tls_tail_cache_active && !profile.stem && !profile.scalp_fill &&
                tls_tail_cache.slots[1].state == ExteriorTailSlot::State::invalid_independent)
                return {};
            if (locked_keep_floor == 0 && prefix_clean_return &&
                tls_prefix_memo.same_key(*pin, true, narrow_bank_side) &&
                tls_prefix_memo.failed_j > 0 &&
                tls_prefix_memo.failed_j + 4 < join &&
                tls_prefix_memo.failed_j + 5 <= tls_prefix_memo.saved_knots.size()) {
                // Find an unmodified 3-knot anchor in prefix right after failed_j + 1 (allows arbitrary
                // corner cuts at scalp launch prefix[0..4] as long as the cut region is strictly before the anchor!).
                const std::size_t fj = tls_prefix_memo.failed_j;
                const auto &sk = tls_prefix_memo.saved_knots;
                // Anchor begins at some k_knot >= fj + 2 matching prefix[k_pref .. k_pref + 2]
                // AND prefix[k_pref - 1 .. k_pref + 3] has no sharp corners (so condition_knots is decoupled across the anchor).
                std::size_t anchor_pref = 0;
                for (std::size_t kk = fj + 2; kk + 2 < join && !anchor_pref; ++kk) {
                    const auto &a0 = sk[kk], &a1 = sk[kk + 1], &a2 = sk[kk + 2];
                    for (std::size_t kp = 1; kp + 3 < keep; ++kp) {
                        if (InlandPrefixMemo::same_knot(a0, prefix[kp]) &&
                            InlandPrefixMemo::same_knot(a1, prefix[kp + 1]) &&
                            InlandPrefixMemo::same_knot(a2, prefix[kp + 2])) {
                            if (turn_cos(prefix[kp - 1].sample.position, prefix[kp].sample.position, prefix[kp + 1].sample.position) >= profile.corner_cos &&
                                turn_cos(prefix[kp].sample.position, prefix[kp + 1].sample.position, prefix[kp + 2].sample.position) >= profile.corner_cos &&
                                turn_cos(prefix[kp + 1].sample.position, prefix[kp + 2].sample.position, prefix[kp + 3].sample.position) >= profile.corner_cos) {
                                anchor_pref = kp;
                                break;
                            }
                        }
                    }
                }
                if (anchor_pref > 0 && anchor_pref + 6 < keep) {
                    // Also check the current (last, front) didn't trigger near_return with prefix[0..anchor_pref+2]:
                    // build conservative bounding box covering both saved_knots[0..fj+2] and prefix[0..anchor_pref+2].
                    auto fb = make_box(sk[0].sample.position, 0.f);
                    for (std::size_t k = 1; k <= fj + 2; ++k)
                        expand_box(fb, sk[k].sample.position, 0.f);
                    for (std::size_t k = 0; k <= anchor_pref + 2; ++k)
                        expand_box(fb, prefix[k].sample.position, 0.f);
                    auto cur_seg = make_box(last, max_gap);
                    expand_box(cur_seg, front.sample.position, max_gap);
                    if (!boxes_overlap(fb, ext_box) && !boxes_overlap(fb, cur_seg)) {
                        locked_keep_floor = anchor_pref + 6;
                        locked_fail_box = fb;
                    }
                }
            }
        }
    }
    return {};
}

std::optional<ScalpPin> crown_pin(const SourceAnalysis &a, float x, float y) {
    const auto hit = crown_skin_at(a, x, y);
    return hit ? region_pin(a, hit->position, a.frame.scene_mm(.10f), hit->normal) : std::nullopt;
}

// Fit a single convex launch across the part to the measured bank. The
// handle lengths are scaled with the span. Derivatives match at handoff.
std::optional<ScalpPin> part_takeoff(const SourceAnalysis &a, const DraftCurve &curve,
                                     std::span<const DraftPoint> exterior, const FiberProfile &profile,
                                     RootedFiber &fiber) {
    const auto first = exterior.front().sample.position;
    const float mm = a.frame.scene_mm(1.f), r = a.cranial.skull_radius;
    const auto &part = a.parting;
    const auto pinned_root = curve.pin.triangle >= 0 ? scalp_pin_position(a.scalp, curve.pin) : first;
    if (!part.split() || curve.braid_bundle >= 0 || curve.updo_region == MTG_UPDO_COIL ||
        curve.updo_region == MTG_UPDO_CAP)
        return {};
    const auto end_weight = [&](Vec3f p) {
        const auto knot = part.at(p.x);
        const float from_end = std::min(p.x - part.knots.front().x, part.knots.back().x - p.x);
        return smooth((from_end + 14.f * mm) / (32.f * mm)) *
               smooth((p.z - knot.z + .30f * r) / (.16f * r));
    };
    const float bank_weight = std::max(end_weight(first), end_weight(pinned_root));
    if (bank_weight < .02f || std::abs(part.distance(first)) > .63f * r)
        return {};
    const float initial = part.distance(first);
    const float side = std::copysign(1.f, initial);
    const float scatter = 2.f * curve.flyaway_key - 1.f;
    const float x = first.x + 4.5f * scatter * mm;
    const float sweep = std::lerp(17.f, 31.f, curve.density_key) * mm;
    // Stagger follicles without forming periodic rows or planting them on the
    // opposite bank. The end weight still blends the pin into the fringe.
    const float valley_foot = std::lerp(.16f, 2.7f, curve.flyaway_key) * mm;
    const float bank = std::max(valley_foot, std::abs(initial) - sweep + 2.8f * scatter * mm);
    const auto foot = curve.pin.triangle >= 0 ? std::optional{curve.pin} :
        crown_pin(a, x, std::lerp(first.y, part.at(x).y + side * bank, bank_weight));
    if (!foot)
        return {};
    const auto root = scalp_pin_position(a.scalp, *foot);
    const auto normal = scalp_normal(a, *foot);
    if (normal.z < .48f || end_weight(root) < .01f)
        return {};
    const auto &front = exterior.front();
    const float bank_side = curve.pin.triangle >= 0 ? std::copysign(1.f, part.distance(root)) : side;
    const float launch_tilt = a.scalp.is_explicit || a.explicit_head ? std::lerp(.11f, .32f, curve.flyaway_key) :
        std::lerp(.34f, .46f, curve.flyaway_key);
    const float min_span = std::min(30.f * mm, .30f * r);
    const float max_span = std::min(56.f * mm, .73f * r);
    thread_local std::vector<DraftPoint> knots;
    knots.clear();
    knots.reserve(exterior.size() + 1);
    float remaining = 0.f;
    for (std::size_t j = 1; j < exterior.size(); ++j)
        remaining += length(exterior[j].sample.position - exterior[j - 1].sample.position);
    for (std::size_t j = 0; j + 2 < exterior.size(); ++j) {
        if (j)
            remaining -= length(exterior[j].sample.position - exterior[j - 1].sample.position);
        if (remaining < .23f * r)
            break;
        const auto join = exterior[j].sample.position;
        const auto delta = join - root;
        const float span = length(delta);
        if (length(join - first) > .60f * r)
            break;
        const float across = bank_side * (part.distance(join) - part.distance(root));
        if (span < min_span || span > max_span || across < .52f * span ||
            std::abs(delta.x) > .85f * across + 4.f * mm)
            continue;
        const auto advance = unit(exterior[j + 1].sample.position - join);
        if (dot(unit(delta), advance) < .56f)
            continue;
        const auto lateral = unit(tangent(delta, normal));
        const auto launch = unit(normal + lateral * launch_tilt);
        const auto axis = unit(cross(normal, lateral));
        if (length(axis) < .5f)
            continue;
        for (const float scale : {1.f, .78f, .57f}) {
            const auto arch = CrownArch{root + launch * (span * .55f * scale),
                                       join - advance * (span * .39f * scale)};
            const auto a0 = arch.first - root, a1 = arch.last - arch.first, a2 = join - arch.last;
            if (dot(cross(a0, a1), axis) <= 0.f || dot(cross(a0, a2), axis) <= 0.f ||
                dot(cross(a1, a2), axis) <= 0.f)
                continue;
            knots.assign(1, DraftPoint{{root, normal, {}}, front.radius, front.volume_depth});
            knots.insert(knots.end(), exterior.begin() + j, exterior.end());
            if (fit_fiber(a, *foot, knots, 1, profile, fiber, false, &arch))
                return foot;
        }
    }
    return {};
}

} // namespace

std::optional<ScalpPin> geodesic_detail::root_on_route(const SourceAnalysis &a, const ScalpRoute &route,
                                     std::span<const DraftPoint> exterior, const DraftCurve &curve,
                                     const FiberProfile &profile, RootedFiber &fiber, const LaunchPlan &plan) {
    const ExteriorTailGuard tail_guard(exterior);
    const auto front = exterior.front().sample.position;
    const float radius = a.cranial.skull_radius;
    const float mm = a.frame.canonical_mm(1);
    const auto heading = unit(exterior[1].sample.position - front);
    fiber.authored_shell_entry = 0;
    if (profile.stem) {
        if (route.core.size() < 2)
            return {};
        if (length(curve.plume_width_axis) > .5f && curve.kind != CurveKind::macro_guide) {
            const auto stem = position(a, exterior.front().sample.support);
            const auto root = scalp_pin_position(a.scalp, route.pin);
            const auto displacement = (front - stem) * .78f;
            thread_local std::vector<Vec3f> core;
            core.assign(route.core.begin() + 1, route.core.end());
            for (auto &point : core)
                point = point + displacement;
            if (const auto pin = region_pin(a, root + displacement, .12f * radius, {}, &route.pin);
                pin && grow_rooted(a, curve, *pin, *pin, core, exterior, profile, fiber, true))
                return pin;
        }
        if (grow_rooted(a, curve, route.pin, route.pin, std::span(route.core).subspan(1), exterior,
                        profile, fiber, true))
            return route.pin;
        return {};
    }
    // A cap-mounted lobe should emerge along its own tangent. Landing at
    // the opposite end via the component potential makes a visible hairpin
    // over the lobe. Try a short, buried lead-in on the local bed first;
    // grow_rooted still certifies the complete approach and measured rail.
    const auto front_relative = front - a.cranial.head_center;
    const bool mounted = curve.braid_bundle >= 0 && profile.ascending_feature;
    // Cap and fringe rails at a high crown junction need a short local bed
    // lead-in. The old pin.triangle < 0 guard sent measured cap/bang rails
    // through the distant radial takeoff, exposing the seam behind a lobe or
    // the temple bangs. Stems are handled above and never enter this branch.
    const bool cap = (curve.updo_region == MTG_UPDO_CAP ||
                      (curve.foreground_tier == MTG_TIER_FRINGE && front_relative.z > .45f * radius &&
                       std::hypot(front_relative.x, front_relative.y) < 1.30f * radius)) &&
                     length(front_relative) < 1.55f * radius;
    if ((mounted || cap) && !a.scalp.is_explicit) {
        const auto along = unit(exterior[std::min<std::size_t>(4, exterior.size() - 1)].sample.position - front);
        const auto up = unit(front - a.cranial.head_center);
        const auto side = unit(cross(up, along));
        for (float scale : {1.f, .45f, 0.f}) {
            const float lead = (.20f + .07f * curve.density_key) * radius * scale;
            const auto seed = front - along * lead + side * ((curve.flyaway_key - .5f) * .06f * radius);
            const auto pin = pin_to_scalp(a.scalp, seed, 1.18f * radius);
            if (!pin)
                continue;
            const auto root = scalp_pin_position(a.scalp, *pin);
            const auto normal = scalp_normal(a, *pin);
            const auto delta = front - root;
            const float span = length(delta);
            if (cap && (span > .55f * radius || dot(delta, along) < -.12f * span || crosses_part(a, root, front)))
                continue;
            if (dot(delta, normal) < .02f * span)
                continue;
            const auto bend = mix(root, front, .74f) - along * (.28f * lead);
            if (grow_rooted(a, curve, *pin, *pin, std::array{bend}, exterior, profile, fiber, true))
                return pin;
            // Curve a longer approach along the fitted head instead of
            // cutting a chord across an unsupported pocket behind the lock.
            const auto center = a.cranial.head_center;
            const auto bow = center + unit(mix(root, front, .5f) - center) *
                                          (.5f * (length(root - center) + length(front - center)));
            if (grow_rooted(a, curve, *pin, *pin, std::array{bow, bend}, exterior, profile, fiber, true))
                return pin;
        }
    }
    if (const auto pin = part_takeoff(a, curve, exterior, profile, fiber))
        return pin;
    // A short rail ending on the crown is a broken patch of a lock. Its
    // endpoint sticks out as stubble if attached to an artificial root here.
    if (!profile.scalp_fill && curve.updo_region < 0 && on_part(a, front) &&
        on_part(a, exterior.back().sample.position) && length(exterior.back().sample.position - front) < .31f * radius)
        return {};
    if (curve.pin.triangle >= 0) {
        auto landing = a.scalp.is_explicit ? region_pin(a, front, authored_roof_reach * radius, {}, &curve.pin)
                                           : radial_pin(a, unit(front - a.cranial.head_center), &curve.pin);
        if (!landing && !a.scalp.is_explicit)
            landing = pin_to_scalp(a.scalp, front);
        if (landing && (grow_rooted(a, curve, curve.pin, *landing, {}, exterior, profile, fiber) ||
                        grow_rooted(a, curve, curve.pin, *landing, {}, exterior, profile, fiber, true)))
            return curve.pin;
        return {};
    }
    auto attempt = [&](ScalpPin landing, Vec3f forward, float reach,
                       std::span<const Vec3f> core) -> std::optional<ScalpPin> {
        const auto p = scalp_pin_position(a.scalp, landing);
        const auto n = scalp_normal(a, landing);
        const auto axis = unit(tangent(plan.forward, n));
        auto along = unit(tangent(forward, n));
        if (length(along) < .5f)
            along = scalp_flow(a, p, n);
        const bool family = !profile.ascending_feature && length(axis) > .5f;
        const auto lateral = family ? plan.transverse : unit(cross(n, along));
        const auto scatter = family ? plan.offset : (2.f * curve.flyaway_key - 1.f) * .80f * reach;
        const auto lead = family ? .91f : .58f + .88f * curve.density_key;
        const auto run = unit(exterior[std::min<std::size_t>(4, exterior.size() - 1)].sample.position - front);
        // Rank actual certified fits, not just pins. The cache is scoped to
        // this same exterior; each trial owns independent prefix controls.
        std::optional<ScalpPin> best;
        float cost = INFINITY;
        thread_local RootedFiber trial;
        unsigned successes = 0;
        for (unsigned k = 0; k < 5; ++k) {
            const bool planned = k == 0;
            if (planned && (!family || plan.seat.triangle < 0))
                continue;
            const float scale = std::array{1.f, 1.f, .58f, .25f, 0.f}[k];
            const auto dir = family && k == 1 ? unit(axis + along * .55f) : along;
            const auto base = planned ? scalp_pin_position(a.scalp, plan.seat) : p - dir * (scale * lead * reach);
            if (planned && length(base - p) > .37f * radius)
                continue;
            const auto seed = base + lateral * (scale * scatter);
            const auto pin = region_pin(a, seed, std::min(.13f * radius, reach), {}, &landing);
            if (!pin || !grow_rooted(a, curve, *pin, landing, core, exterior, profile, trial))
                continue;
            const auto &points = trial.points;
            const auto root = points[0].sample.position;
            const auto launch = unit(points[1].sample.position - root);
            const auto normal = scalp_normal(a, *pin);
            float worst = dot(launch, run), turn = 0.f;
            unsigned crossings = 0;
            for (unsigned j = 1; j < points.size() && j <= trial.gather + 4; ++j) {
                const auto x = points[j - 1].sample.position, y = points[j].sample.position;
                worst = std::min(worst, dot(unit(y - x), launch));
                if (j > 1)
                    turn += length(unit(y - x) - unit(x - points[j - 2].sample.position));
                crossings += crosses_part(a, x, y);
            }
            const float score = 4.f * crossings + 2.8f * std::max(0.f, .15f - worst) +
                                .9f * std::max(0.f, turn - 1.15f) +
                                (family ? .65f * (1.f - dot(axis, unit(tangent(launch, normal)))) : 0.f) +
                                2.f * std::max(0.f, dot(launch, normal) - .74f) + (planned ? 0.f : .18f);
            if (score < cost) {
                cost = score;
                best = pin;
                std::swap(fiber, trial);
            }
            if (!family || cost < .18f || ++successes == 2)
                break;
        }
        return best;
    };
    const auto inset = inset_core(a, exterior.front().sample);
    if (const auto direct = local_scalp_pin(a, exterior.front().sample, inset);
        direct && (!a.scalp.is_explicit || cranial_follicle(a, scalp_pin_position(a.scalp, *direct)))) {
        // The direct projection is the exit witness. The plan's seat is the
        // upstream follicle: grow_rooted must trace between those stations.
        if (const auto pin = attempt(*direct, heading, .15f * radius, {}))
            return pin;
        if (grow_rooted(a, curve, *direct, *direct, {}, exterior, profile, fiber, true))
            return direct;
    }
    // At the anterior rim the closest pin can be across an exposed gap.
    // Search upstream along the measured rail on its own bank before using
    // a graph detour. Keep the whole exterior and certify the new gather.
    if (a.scalp.is_explicit && !profile.ascending_feature && heading.z < 0.f &&
        front_relative.x > .20f * radius && front_relative.z < .64f * radius) {
        const auto upstream = unit(front - exterior[std::min<std::size_t>(4, exterior.size() - 1)].sample.position);
        for (const float lead : {.12f, .24f, .36f}) {
            const auto seed = front + upstream * (lead * radius);
            const auto pin = region_pin(a, seed, .26f * radius, {}, route.pin.triangle >= 0 ? &route.pin : nullptr);
            if (!pin)
                continue;
            const auto root = scalp_pin_position(a.scalp, *pin);
            if (a.parting.split() && a.parting.distance(root) * a.parting.distance(front) < 0.f)
                continue;
            if (grow_rooted(a, curve, *pin, *pin, {}, exterior, profile, fiber, true))
                return pin;
        }
    }
    // A route may have been provisionally seeded on the neck. Do not
    // scatter that seed across the hairline or retry it as a narrow tie.
    if (route.core.size() < 2 || (a.scalp.is_explicit && !cranial_follicle(a, route.core.front())))
        return {};
    const auto takeoff = route.core.front();
    const auto rail = std::span(route.core).subspan(1);
    // A cap rail can start beyond the actual hairline. Its shortest graph
    // path then runs from the crown down the same bank that the rail climbs.
    // Seat it at the first reachable upstream bed instead of going out and
    // back. Keep the entire downstream arm, including its throat witness.
    const bool bank = !a.scalp.is_explicit && !profile.ascending_feature && curve.braid_bundle < 0 &&
                      length(front - a.cranial.head_center) < 1.55f * radius &&
                      (cap || dot(front - takeoff, heading) < 0.f);
    if (bank && length(front - takeoff) > .32f * radius) {
        const auto initial = length(takeoff - front);
        for (std::size_t j = 1; j + 2 < exterior.size(); ++j) {
            const auto &seat = exterior[j].sample;
            if (length(takeoff - seat.position) > initial - .10f * radius)
                continue;
            const auto pin = local_scalp_pin(a, seat, inset_core(a, seat));
            if (!pin)
                continue;
            const auto root = scalp_pin_position(a.scalp, *pin);
            const auto along = unit(exterior[j + 2].sample.position - seat.position);
            if (length(seat.position - root) > .45f * radius || dot(seat.position - root, along) < -.05f * radius)
                continue;
            if (grow_rooted(a, curve, *pin, *pin, {}, exterior.subspan(j), profile, fiber, true))
                return pin;
        }
    }
    // A graph connection can go around the blind end of a tube and
    // approach a proximal exterior fragment from below. Such a connection
    // cannot supply a forward graft. Let the contact solver use a donor
    // on the incoming wall instead, before this prefix propagates to peers.
    if (!a.scalp.is_explicit && !profile.ascending_feature && !cap && rail.size() > 2) {
        const auto head = a.cranial.head_center;
        const auto start = length(front - head);
        const auto up = unit(a.cranial.crown_center - head);
        const auto departure = exterior[std::min<std::size_t>(3, exterior.size() - 1)].sample.position - front;
        for (const auto p : rail)
            if (length(p - head) > std::max(1.65f * radius, start + .35f * radius) &&
                dot(front - p, up) > .40f * radius && dot(front - p, departure) < 0.f)
                return {};
    }
    auto reach = std::lerp(.21f, .39f, curve.density_key) * radius;
    // First try a shorter arch into a compatible witness along the measured
    // route. Retain the full channel when a tight fold blocks that shortcut.
    for (std::size_t skip : {std::min<std::size_t>(rail.size(), 3), std::size_t(0)}) {
        if (skip && (length(front - takeoff) > .36f * radius ||
                     !cavity_clear(a, takeoff, skip < rail.size() ? rail[skip] : front)))
            continue;
        if (const auto pin = attempt(route.pin, rail.front() - takeoff, std::max(reach, 8.f * mm), rail.subspan(skip)))
            return pin;
    }
    if (grow_rooted(a, curve, route.pin, route.pin, rail, exterior, profile, fiber, true))
        return route.pin;
    return narrow_takeoff(a, route, exterior, curve, profile, fiber);
}

namespace {

// Certify each edited chord against the measured envelope. The cranial
// bed and the inland route have their own support rules, since the guide can
// be underneath a closed lock before it meets the authored exterior rail.
// A closed section licenses a medial route but must have opposing walls in
// two independent directions. A crease or two nearby curls are not a tube.
bool enclosed_fiber_probe(const SourceAnalysis &a, Vec3f p, const SurfaceHit &wall, float reach,
                          ComponentId component = invalid_id) {
    if (dot(p - wall.position, wall.normal) >= -a.frame.scene_mm(.08f))
        return false;
    const auto wall_in_direction = [&](Vec3f direction) {
        auto hit = ray_cast(a.mesh, a.exterior_bvh, p, direction, reach);
        // Closed thick sections retain their measured inner wall in the
        // cavity tree after peeling. It still belongs to the same blade.
        if (component >= 0 && !a.cavity_barrier_bvh.nodes.empty()) {
            const auto back_wall = ray_cast(a.mesh, a.cavity_barrier_bvh, p, direction, hit ? hit->distance : reach);
            if (back_wall && a.faces[back_wall->ref.face].component == component)
                hit = back_wall;
        }
        return hit;
    };
    std::optional<Vec3f> first_axis;
    for (const auto axis : {wall.normal, Vec3f{1, 0, 0}, Vec3f{0, 1, 0}, Vec3f{0, 0, 1}}) {
        if (first_axis && std::abs(dot(*first_axis, axis)) > .94f)
            continue;
        const auto front = wall_in_direction(axis);
        if (!front || dot(front->normal, axis) <= .22f ||
            (component >= 0 && a.faces[front->ref.face].component != component))
            continue;
        const auto back = wall_in_direction(axis * -1.f);
        if (back && dot(back->normal, axis) < -.22f &&
            (component < 0 || a.faces[back->ref.face].component == component)) {
            if (first_axis)
                return true;
            first_axis = axis;
        }
    }
    return false;
}

// The measured exterior cannot jump to an opposing sheet. Unattributed
// inland controls have a scalp-bed or enclosed-volume witness instead.
bool fiber_probe_supported(const SourceAnalysis &a, Vec3f p, Vec3f normal, ComponentId component, bool inland) {
    const float reach = a.frame.scene_mm(3.8f);
    if (has_exterior_within(a, p, reach, {normal, inland ? -1.f : .28f, component}))
        return true;
    if (inland) {
        const float bed = std::max(a.frame.scene_mm(12.f), .083f * a.cranial.skull_radius);
        const auto &bounds = a.scalp.bvh.nodes.front().bounds;
        if (p.z > bounds.min.z - bed && p.z < bounds.max.z + bed &&
            p.y > bounds.min.y - bed && p.y < bounds.max.y + bed &&
            p.x > bounds.min.x - bed && p.x < bounds.max.x + bed) {
            const auto foot = region_pin(a, p, bed);
            if (foot && length(scalp_pin_position(a.scalp, *foot) - p) <= bed)
                return true;
        }
        const auto depth = .32f * a.cranial.skull_radius;
        if (const auto wall = nearest_exterior(a, p, depth, {}))
            return enclosed_fiber_probe(a, p, *wall, depth);
        return false;
    }
    const float blade = a.frame.scene_mm(3.5f);
    const float depth = std::min(.19f * a.cranial.skull_radius, a.frame.scene_mm(28.f));
    const auto wall = nearest_exterior(a, p, depth, {{}, -1.f, component});
    if (!wall || dot(p - wall->position, wall->normal) > a.frame.scene_mm(.08f))
        return false;
    if (wall->distance <= blade) {
        const auto front = ray_cast(a.mesh, a.exterior_bvh, p, normal, blade);
        if (front && dot(front->normal, normal) > .35f &&
            (component < 0 || a.faces[front->ref.face].component == component)) {
            const auto back = ray_cast(a.mesh, a.exterior_bvh, p, normal * -1.f, blade);
            if (back && front->distance + back->distance <= blade && dot(back->normal, normal) < -.35f &&
                (component < 0 || a.faces[back->ref.face].component == component))
                return true;
        }
    }
    // A broad lock can have its medial samples farther from either wall
    // than a thin-ribbon tolerance. Require independent enclosing sections
    // on the same source component before accepting such a chord.
    return enclosed_fiber_probe(a, p, *wall, depth, component);
}

bool fiber_edit_span(const SourceAnalysis &a, const PathSample &from, const PathSample &to, bool inland,
                     bool root_bed = false) {
    if (root_bed)
        return scalp_approach_supported(a, from.position, to.position);
    if (!cavity_clear(a, from.position, to.position))
        return false;
    const auto left = from.support.face, right = to.support.face;
    const auto component = inland ? invalid_id : right >= 0 ? a.faces[right].component :
        left >= 0 ? a.faces[left].component : invalid_id;
    if (!inland && left >= 0 && a.faces[left].component != component)
        return false;
    const auto span = to.position - from.position;
    const auto probe = [&](float u) {
        return fiber_probe_supported(a, from.position + span * u,
            unit(mix(from.outward, to.outward, u)), component, inland);
    };
    if (!probe(.5f) || !probe(.25f) || !probe(.75f))
        return false;
    const int density = int(std::ceil(length(span) / a.frame.scene_mm(22.f)));
    for (int j = 0; density > 2 && j < density; ++j) {
        const float station = (j + .5f) / density;
        if (station != .25f && station != .5f && station != .75f && !probe(station))
            return false;
    }
    return true;
}

// Shorten the bind region on channels whose surface witness is already
// distal. Keep the stations that actually belong to the cranial launch.
void locate_gather_exit(const SourceAnalysis &a, RootedFiber &fiber) {
    const auto &points = fiber.points;
    const auto original = fiber.gather;
    const float mm = a.frame.scene_mm(1.f);
    float approach = 0.f;
    for (std::size_t j = 1; j <= original; ++j)
        approach += length(points[j].sample.position - points[j - 1].sample.position);
    if (approach < 68.f * mm)
        return;
    float arc = 0.f;
    const float departure = std::max(12.f * mm, .095f * a.cranial.skull_radius);
    for (std::size_t j = 1; j < original; ++j) {
        const auto p = points[j].sample.position;
        arc += length(p - points[j - 1].sample.position);
        if (j < 4 || arc < 22.f * mm)
            continue;
        if (!near_scalp(a.scalp, p, departure) || arc > 50.f * mm) {
            fiber.gather = std::uint32_t(j);
            return;
        }
    }
}

// Bring dense off-surface witnesses back toward their original sheet before
// fairing. Leave points already supported by a scalp or medial section alone.
void seat_fiber(const SourceAnalysis &a, RootedFiber &fiber, const FiberProfile &profile) {
    if (profile.scalp_fill)
        return;
    auto &path = fiber.points;
    const float mm = a.frame.scene_mm(1.f);
    const auto rail = fiber.surface_rail_start;
    for (std::size_t j = fiber.gather + 1; j + 1 < path.size(); ++j) {
        auto &sample = path[j].sample;
        const bool inland = j < rail;
        const auto face = sample.support.face;
        const auto component = inland || face < 0 ? invalid_id : a.faces[face].component;
        const float normal_limit = inland ? -1.f : .25f;
        const SurfaceFilter filter{sample.outward, normal_limit, component};
        if (face >= 0 && dot(a.faces[face].normal, sample.outward) >= normal_limit) {
            const auto &t = a.mesh.triangles[face];
            const auto v0 = a.mesh.vertices[t[0]], v1 = a.mesh.vertices[t[1]], v2 = a.mesh.vertices[t[2]];
            const auto w = sample.support.barycentric;
            const auto ref_p = v0 * w.x + v1 * w.y + v2 * w.z;
            if (length(ref_p - sample.position) < 2.9f * mm)
                continue;
        }
        if (has_exterior_within(a, sample.position, 2.9f * mm, filter))
            continue;
        const auto anchor = nearest_exterior(a, sample.position, 16.f * mm, filter);
        if (!anchor || anchor->distance < 2.9f * mm ||
            (inland && fiber_probe_supported(a, sample.position, sample.outward, component, true)))
            continue;
        const auto p = path[j - 1].sample.position, q = path[j + 1].sample.position;
        const auto &x = sample.position;
        const auto delta = anchor->position - x;
        const auto step = delta * (1.f - 1.55f * mm / anchor->distance);
        for (float scale : {1.f, .66f, .33f}) {
            const auto y = x + step * scale;
            if (turn_cos(p, y, q) <= .03f ||
                (j > 1 && turn_cos(path[j - 2].sample.position, p, y) <= .03f) ||
                (j + 2 < path.size() && turn_cos(y, q, path[j + 2].sample.position) <= .03f) ||
                !cavity_clear(a, p, y) || !cavity_clear(a, y, q))
                continue;
            sample.position = y;
            break;
        }
    }
}

// Remove staircase oscillations before measuring curvature. On the compact
// path the same pass rounds a residual corner without shifting the follicle.
void fair_fiber(const SourceAnalysis &a, RootedFiber &fiber, const FiberProfile &profile, bool compacted) {
    auto &path = fiber.points;
    const auto gather = std::size_t(fiber.gather);
    const auto rail = std::size_t(fiber.surface_rail_start);
    const float mm = a.frame.scene_mm(1.f);
    const auto position = [&](std::size_t i) { return path[i].sample.position; };
    const auto supported = [&](std::size_t end, const PathSample &p, const PathSample &q) {
        return fiber_edit_span(a, p, q, end <= rail, end <= gather || profile.scalp_fill);
    };
    for (int pass = 0; pass < 3; ++pass) {
        for (std::size_t offset = 1; offset + 1 < path.size(); ++offset) {
            const auto j = pass == 1 ? path.size() - 1 - offset : offset;
            if (!compacted && j < gather)
                continue;
            const auto pivot = position(j), left = position(j - 1), right = position(j + 1);
            const auto bend = turn_cos(left, pivot, right);
            if (bend >= (compacted ? .78f : .94f))
                continue;
            const bool pinned = j <= 1 || j == gather;
            auto k = pinned ? j + 1 : j;
            if (k == gather) {
                if (j <= 2)
                    continue;
                k = j - 1;
            }
            if (k + 1 >= path.size())
                continue;
            const auto p = position(k), before = position(k - 1), after = position(k + 1);
            const auto h0 = length(p - before), h1 = length(after - p);
            const auto balanced = mix(before, after, h0 / (h0 + h1));
            const auto desired = pinned ? pivot + unit(right - left) * h0 :
                compacted ? before * .25f + p * .5f + after * .25f : mix(p, balanced, .62f);
            const auto joints = [&](Vec3f q) {
                return std::array{k > 1 ? turn_cos(position(k - 2), before, q) : 1.f,
                                  turn_cos(before, q, after),
                                  k + 2 < path.size() ? turn_cos(q, after, position(k + 2)) : 1.f};
            };
            const auto prior = joints(p);
            const float old_min = *std::min_element(prior.begin(), prior.end());
            auto sample = path[k].sample;
            for (const auto q : {desired, mix(p, balanced, .55f)}) {
                const auto delta = q - p;
                const auto step = delta * std::min(1.f, (compacted ? 5.f : 2.8f) * mm /
                    std::max(length(delta), 1e-12f));
                bool accepted = false;
                for (float scale : {1.f, .5f, .25f}) {
                    sample.position = p + step * scale;
                    const auto next = joints(sample.position);
                    if (next[j + 1 - k] <= bend || *std::min_element(next.begin(), next.end()) <
                        std::max(.015f, old_min - .005f))
                        continue;
                    if (supported(k, path[k - 1].sample, sample) && supported(k + 1, sample, path[k + 1].sample)) {
                        path[k].sample = sample;
                        accepted = true;
                        break;
                    }
                }
                if (accepted || !compacted)
                    break;
            }
        }
    }
}

constexpr std::size_t max_fiber_controls = 52;
constexpr std::size_t max_gather_index = 6;

// Fitting and fairing may still leave dense neighbors straddling a narrow
// shell gap. Seat the two handles of that edge together. A shortest point
// projection alone tends to fold one control in front of its neighbor.
void seat_remaining_spans(const SourceAnalysis &a, RootedFiber &fiber, const FiberProfile &profile,
                          bool allocate_control = false) {
    if (profile.scalp_fill)
        return;
    auto &path = fiber.points;
    const auto gather = std::size_t(fiber.gather);
    const auto rail = std::size_t(fiber.surface_rail_start);
    const float mm = a.frame.scene_mm(1.f);
    const auto position = [&](std::size_t j) { return path[j].sample.position; };
    const auto valid = [&](std::size_t start) {
        return fiber_edit_span(a, path[start].sample, path[start + 1].sample,
                               start + 1 <= rail, start < gather);
    };
    for (std::size_t j = gather; j + 1 < path.size(); ++j) {
        if (valid(j))
            continue;
        auto &left = path[j].sample;
        auto &right = path[j + 1].sample;
        const auto p = left.position, q = right.position;
        const bool inland = j + 1 <= rail;
        const auto l_face = left.support.face, r_face = right.support.face;
        const auto component = inland ? invalid_id : r_face >= 0 ? a.faces[r_face].component :
            l_face >= 0 ? a.faces[l_face].component : invalid_id;
        const bool before = j && valid(j - 1);
        const bool after = j + 2 < path.size() && valid(j + 1);
        for (float u : {.50f, .25f, .75f}) {
            const auto x = mix(p, q, u);
            const auto n = unit(mix(left.outward, right.outward, u));
            if (fiber_probe_supported(a, x, n, component, inland))
                continue;
            auto delta = Vec3f{};
            auto gap = std::numeric_limits<float>::infinity();
            if (const auto hit = nearest_exterior(a, x, 13.f * mm, {n, inland ? -1.f : .23f, component})) {
                gap = hit->distance - 2.3f * mm;
                delta = unit(hit->position - x) * gap;
            }
            if (inland) {
                const auto bed = std::max(12.f * mm, .083f * a.cranial.skull_radius);
                if (const auto pin = region_pin(a, x, 6.f * mm)) {
                    const auto foot = scalp_pin_position(a.scalp, *pin);
                    const auto v = foot - x;
                    const float depth = length(v) - bed + .6f * mm;
                    if (depth > 0.f && depth < std::min(gap, 8.f * mm)) {
                        gap = depth;
                        delta = unit(v) * depth;
                    }
                }
            }
            if (gap > 11.f * mm || gap <= 0.f)
                continue;
            const float l = j == gather ? 0.f : 1.f - u;
            const float r = j + 2 == path.size() ? 0.f : u;
            const float size = l * (1.f - u) + r * u;
            if (size <= 0.f)
                continue;
            for (float extra : {1.f, 1.25f, 1.6f}) {
                left.position = p + delta * (extra * l / size);
                right.position = q + delta * (extra * r / size);
                bool monotonic = true;
                for (auto k = std::max<std::size_t>(j - 1, 1); k <= j + 2 && k + 1 < path.size(); ++k)
                    monotonic &= turn_cos(position(k - 1), position(k), position(k + 1)) >= .024f;
                if (monotonic && valid(j) && (!before || valid(j - 1)) && (!after || valid(j + 1)))
                    break;
                left.position = p;
                right.position = q;
            }
            if (length(left.position - p) + length(right.position - q) > 0.f)
                break;
        }
        if (!allocate_control || inland || component < 0 || path.size() >= max_fiber_controls || valid(j))
            continue;
        // If moving an endpoint would bend neighboring spans, keep the
        // endpoints and add a station on the compatible wall of this curl.
        const auto delta = q - p;
        const auto direction = unit(delta);
        std::optional<DraftPoint> station;
        float penalty = std::numeric_limits<float>::infinity();
        for (const float u : {.5f, .36f, .64f, .25f, .75f}) {
            auto point = interpolate(path[j], path[j + 1], u);
            const auto center = point.sample.position;
            const auto normal = point.sample.outward;
            const auto wall = nearest_exterior(a, center, 15.f * mm, {normal, .35f, component});
            if (!wall || !cavity_clear(a, center, wall->position))
                continue;
            for (const float inset : {.55f, 1.2f, .15f}) {
                point.sample = {wall->position - wall->normal * (inset * mm), wall->normal, wall->ref};
                const auto v = point.sample.position;
                const float cost = length(v - center);
                if (cost >= penalty || dot(unit(v - p), direction) < .70f || dot(unit(q - v), direction) < .70f ||
                    turn_cos(p, v, q) < .75f ||
                    (j && turn_cos(position(j - 1), p, v) < .75f) ||
                    (j + 2 < path.size() && turn_cos(v, q, position(j + 2)) < .75f) ||
                    !fiber_edit_span(a, left, point.sample, false, false) ||
                    !fiber_edit_span(a, point.sample, right, false, false))
                    continue;
                penalty = cost;
                station = point;
            }
        }
        if (station) {
            path.insert(path.begin() + j + 1, *station);
            ++j;
        }
    }
}

// The greedy queue can remove a useful witness before discovering that a
// neighboring run cannot be simplified. Search alternative combinations
// of dense stations when a lock exceeds the budget. An arriving edge is the
// state, so every path through it retains the same admissible next turns.
std::vector<std::size_t> find_compact_route(const SourceAnalysis &a, std::span<const DraftPoint> points,
                                           std::span<const float> arc, std::size_t gather, std::size_t rail,
                                           const FiberProfile &profile, std::size_t budget, float min_turn,
                                           bool preserve_witness = true) {
    struct Arrival {
        std::size_t previous;
        std::size_t parent;
        std::size_t count;
        Vec3f tangent;
        float error;
    };
    const auto end = points.size() - 1;
    const float mm = a.frame.scene_mm(1.f);
    thread_local std::vector<Arrival> arrivals;
    thread_local std::vector<std::vector<std::size_t>> at;
    arrivals.clear();
    if (at.size() < points.size())
        at.resize(points.size());
    for (std::size_t j = 0; j < points.size(); ++j)
        at[j].clear();
    const auto position = [&](std::size_t j) { return points[j].sample.position; };
    arrivals.push_back({0, 0, 2, unit(position(1) - position(0)), 0.f});
    at[1].push_back(0);
    for (std::size_t j = 1; j < end; ++j) {
        if (at[j].empty())
            continue;
        // Once sorted, the first compatible arrival is the exact optimum
        // for every outgoing edge from this station.
        std::sort(at[j].begin(), at[j].end(), [&](auto l, auto r) {
            return std::tuple{arrivals[l].count, arrivals[l].error, l} <
                   std::tuple{arrivals[r].count, arrivals[r].error, r};
        });
        const auto limit = std::min(j + (preserve_witness ? 40 : 160),
                                    j < gather ? gather : j < rail && preserve_witness ? rail : end);
        for (auto k = limit; k > j; --k) {
            const auto delta = position(k) - position(j);
            const float span = arc[k] - arc[j];
            const float direct = length(delta);
            const auto ratio = preserve_witness ? .67f : k <= rail ? .15f : .43f;
            if (direct < .05f * mm || (k > j + 1 && direct < ratio * span))
                continue;
            const auto tangent = delta * (1.f / direct);
            std::size_t best = arrivals.size();
            for (auto index : at[j]) {
                const auto &prior = arrivals[index];
                if (prior.count >= (k <= gather ? 7 : budget))
                    break;
                if (dot(tangent, prior.tangent) >= min_turn) {
                    best = index;
                    break;
                }
            }
            if (best == arrivals.size())
                continue;
            const bool interior = k <= rail || profile.scalp_fill;
            if (k > j + 1 && !fiber_edit_span(a, points[j].sample, points[k].sample, interior, k <= gather || profile.scalp_fill))
                continue;
            const float error = arrivals[best].error + (span - direct) + .002f * span * span / mm;
            arrivals.push_back({j, best, arrivals[best].count + 1, tangent, error});
            at[k].push_back(arrivals.size() - 1);
        }
    }
    if (at[end].empty())
        return {};
    auto best = *std::min_element(at[end].begin(), at[end].end(), [&](auto l, auto r) {
        return std::pair{arrivals[l].count, arrivals[l].error} < std::pair{arrivals[r].count, arrivals[r].error};
    });
    std::vector<std::size_t> result{end};
    for (; best; best = arrivals[best].parent)
        result.push_back(arrivals[best].previous);
    result.push_back(0);
    std::reverse(result.begin(), result.end());
    return result;
}

// Fair a short approach with its scalp point and exit fixed. On the part
// banks keep the initial direction and a single convex bend into the lock.
void fair_crown_handoff(const SourceAnalysis &a, RootedFiber &fiber, const FiberProfile &profile) {
    auto &path = fiber.points;
    const auto end = std::size_t(fiber.gather);
    if (end < 3 || end + 1 >= path.size())
        return;
    const auto root = path.front().sample.position, first = path[1].sample.position;
    const auto q = path[end].sample.position;
    const auto initial = unit(first - root);
    const auto forward = unit(path[end + 1].sample.position - q);
    const auto delta = q - root;
    const float mm = a.frame.scene_mm(1.f), span = length(delta);
    const bool bank = on_part(a, root) && !profile.stem;
    if (span < 3.f * mm || span > .63f * a.cranial.skull_radius)
        return;
    constexpr float target_turn = .750f;
    bool sharp = end > max_gather_index;
    for (std::size_t j = 1; j <= end; ++j)
        sharp |= turn_cos(path[j - 1].sample.position, path[j].sample.position,
                          path[j + 1].sample.position) < target_turn;
    if (!sharp)
        return;
    const auto count = std::min(end, max_gather_index);
    std::array<DraftPoint, max_gather_index + 1> prefix{};
    for (std::size_t j = 0; j <= count; ++j)
        prefix[j] = path[j * end / count];
    const auto close_to_approach = [&](Vec3f p) {
        const float limit = std::min(13.f * mm, .27f * span);
        for (std::size_t j = 1; j <= end; ++j) {
            const auto l = path[j - 1].sample.position;
            const auto d = path[j].sample.position - l;
            const auto t = std::clamp(dot(p - l, d) / std::max(dot(d, d), 1e-18f), 0.f, 1.f);
            if (length(p - (l + d * t)) < limit)
                return true;
        }
        return false;
    };
    const auto accept = [&] {
        for (std::size_t j = 1; j <= count; ++j) {
            const auto p0 = prefix[j - 1].sample.position, p1 = prefix[j].sample.position;
            const auto next = j < count ? prefix[j + 1].sample.position : path[end + 1].sample.position;
            if (turn_cos(p0, p1, next) < target_turn || length(p1 - p0) < .05f * mm ||
                !close_to_approach(p1) || (bank && crosses_part(a, p0, p1)) || !scalp_approach_supported(a, p0, p1))
                return false;
        }
        std::copy_n(prefix.begin() + 1, count, path.begin() + 1);
        path.erase(path.begin() + count + 1, path.begin() + end + 1);
        fiber.gather = std::uint32_t(count);
        fiber.surface_rail_start -= std::uint32_t(end - count);
        return true;
    };
    // Fit one cubic, sampling its turning rate as well as its arc length.
    // Closely spaced controls are needed on the bend, not the straight part.
    constexpr std::size_t samples = 48;
    for (const float tilt : {0.f, .25f, .50f, .78f, 1.f}) {
        if (bank && tilt > 0.f)
            break;
        const auto launch = unit(mix(initial, unit(delta), tilt));
        const auto axis = unit(cross(launch, forward));
        for (const float lo : {.36f, .52f, .22f, .72f})
            for (const float hi : {.32f, .48f, .18f, .70f}) {
                const auto h0 = root + launch * (span * lo), h1 = q - forward * (span * hi);
                const auto d0 = h0 - root, d1 = h1 - h0, d2 = q - h1;
                if (bank && length(axis) > .5f &&
                    (dot(cross(d0, d1), axis) < 0.f || dot(cross(d1, d2), axis) < 0.f))
                    continue;
                const auto bezier = [&](float t) {
                    const float u = 1.f - t;
                    return root * (u*u*u) + h0 * (3.f*u*u*t) + h1 * (3.f*u*t*t) + q * (t*t*t);
                };
                std::array<float, samples + 1> stations{};
                auto last = root;
                auto direction = launch;
                for (std::size_t j = 1; j <= samples; ++j) {
                    const auto point = bezier(float(j) / samples);
                    const auto edge = point - last;
                    const auto tangent = unit(edge);
                    stations[j] = stations[j - 1] + length(edge) + .16f * span * length(tangent - direction);
                    last = point;
                    direction = tangent;
                }
                auto next = std::size_t(1);
                for (std::size_t j = 1; j < count; ++j) {
                    const auto station = stations.back() * float(j) / count;
                    while (next < samples && stations[next] < station)
                        ++next;
                    const auto fraction = (station - stations[next - 1]) /
                        std::max(stations[next] - stations[next - 1], 1e-12f);
                    prefix[j].sample.position = bezier((float(next - 1) + fraction) / samples);
                }
                if (bank && dot(unit(prefix[1].sample.position - root), initial) < .965f)
                    continue;
                if (accept())
                    return;
            }
    }
}

// Long traced routes can run around a fold and return to an earlier
// station of the same lock. Remove only a measured, forward reconnection.
// Leave the cranial launch, rail entry, and terminal hook as fitted.
void shorten_repeated_runs(const SourceAnalysis &a, RootedFiber &fiber, const FiberProfile &profile) {
    auto &path = fiber.points;
    if (profile.stem || profile.scalp_fill || path.size() < 65)
        return;
    const auto gather = std::size_t(fiber.gather), rail = std::size_t(fiber.surface_rail_start);
    const float mm = a.frame.scene_mm(1.f), inverse = 1.f / (12.f * mm);
    thread_local std::vector<float> arc;
    arc.resize(path.size());
    arc[0] = 0.f;
    for (std::size_t i = 1; i < path.size(); ++i)
        arc[i] = arc[i - 1] + length(path[i].sample.position - path[i - 1].sample.position);
    if (arc.back() - arc[gather] < 300.f * mm)
        return;
    struct StationEntry {
        int x, y, z;
        std::size_t index;
    };
    thread_local std::vector<StationEntry> stations;
    stations.clear();
    stations.reserve(path.size());
    for (auto i = gather + 1; i + 1 < path.size() && arc.back() - arc[i] > 38.f * mm; ++i) {
        const auto c = cell_at(path[i].sample.position, inverse);
        stations.push_back({c.x, c.y, c.z, i});
    }
    std::sort(stations.begin(), stations.end(), [](const StationEntry &u, const StationEntry &v) {
        if (u.x != v.x) return u.x < v.x;
        if (u.y != v.y) return u.y < v.y;
        if (u.z != v.z) return u.z < v.z;
        return u.index > v.index;
    });
    thread_local std::vector<DraftPoint> retained;
    retained.clear();
    retained.reserve(path.size());
    for (std::size_t i = 0; i < path.size(); ++i) {
        if (i == gather)
            fiber.gather = std::uint32_t(retained.size());
        if (i == rail)
            fiber.surface_rail_start = std::uint32_t(retained.size());
        retained.push_back(path[i]);
        if (i <= gather || i == rail || i + 5 >= path.size())
            continue;
        const auto &start = path[i].sample;
        const auto heading = unit(start.position - retained[retained.size() - 2].sample.position);
        const auto center = cell_at(start.position, inverse);
        const auto limit = i < rail ? rail : path.size() - 1;
        auto next = i + 1;
        for (int x = -1; x <= 1; ++x)
            for (int y = -1; y <= 1; ++y)
                for (int z = -1; z <= 1; ++z) {
                    const int tx = center.x + x, ty = center.y + y, tz = center.z + z;
                    auto hit = std::lower_bound(
                        stations.begin(), stations.end(), StationEntry{tx, ty, tz, 0},
                        [](const StationEntry &u, const StationEntry &v) {
                            if (u.x != v.x) return u.x < v.x;
                            if (u.y != v.y) return u.y < v.y;
                            return u.z < v.z;
                        });
                    for (; hit != stations.end() && hit->x == tx && hit->y == ty && hit->z == tz; ++hit) {
                        const auto k = hit->index;
                        if (k <= next)
                            break; // Sorted descending by index within each cell.
                        if (k >= limit || arc[k] - arc[i] < 68.f * mm)
                            continue;
                        const auto &finish = path[k].sample;
                        const auto delta = finish.position - start.position;
                        const float chord = length(delta);
                        if (chord > 11.5f * mm || chord < .18f * mm ||
                            dot(start.outward, finish.outward) < .48f)
                            continue;
                        const auto incoming = delta * (1.f / chord);
                        const auto outgoing = unit(path[k + 1].sample.position - finish.position);
                        if (dot(heading, incoming) < .72f || dot(incoming, outgoing) < .72f ||
                            !fiber_edit_span(a, start, finish, i < rail, false))
                            continue;
                        next = k;
                    }
                }
        i = next - 1;
    }
    path.assign(retained.begin(), retained.end());
}

// Fit the incoming and outgoing handles of a fixed emergence together.
// The shared tangent and second derivative keep the launch continuous
// without moving either the pinned follicle or the emergence.
void fair_fixed_handoff(const SourceAnalysis &a, RootedFiber &fiber, const FiberProfile &profile) {
    auto &path = fiber.points;
    const auto join = std::size_t(fiber.gather);
    const auto rail = std::size_t(fiber.surface_rail_start);
    constexpr float target = .75f;
    if (join < 3 || join + 2 >= path.size())
        return;
    const auto position = [&](std::size_t j) { return path[j].sample.position; };
    if (turn_cos(position(join - 1), position(join), position(join + 1)) >= target)
        return;
    const float mm = a.frame.scene_mm(1.f);
    for (const auto left : {2u, 3u, 4u}) {
        if (left >= join)
            continue;
        const auto lo = join - left;
        for (const auto right : {2u, 3u, 4u}) {
            const auto hi = join + right;
            if (hi >= path.size() || (rail > join && rail < hi))
                continue;
            const auto p = position(lo), q = position(join), r = position(hi);
            const auto in = unit(q - p), out = unit(r - q);
            const auto t0 = unit(p - position(lo - 1));
            const auto t2 = hi + 1 == path.size() ? unit(r - position(hi - 1)) : unit(position(hi + 1) - r);
            const float first = length(q - p), last = length(r - q);
            if (dot(t0, in) < .10f || dot(t2, out) < .10f || std::min(first, last) < .3f * mm)
                continue;
            for (float blend : {.50f, .32f, .68f}) {
                const auto t1 = unit(mix(in, out, blend));
                if (dot(t1, in) < .55f || dot(t1, out) < .55f)
                    continue;
                std::array<DraftPoint, 9> fit;
                for (auto j = lo; j <= hi; ++j)
                    fit[j - lo] = path[j];
                for (const auto reach : {.82f, .54f, 1.f}) {
                    const FollicleJet start{p, t0 * reach, {}}, pivot{q, t1 * reach, {}}, end{r, t2 * reach, {}};
                    for (auto j = lo + 1; j < join; ++j)
                        fit[j - lo].sample.position = follicle_section(start, pivot, first, float(j - lo) / left);
                    for (auto j = join + 1; j < hi; ++j)
                        fit[j - lo].sample.position = follicle_section(pivot, end, last, float(j - join) / right);
                    const auto at = [&](std::size_t j) { return fit[j - lo].sample.position; };
                    bool valid = turn_cos(position(lo - 1), p, at(lo + 1)) >= target &&
                        (hi + 1 == path.size() || turn_cos(at(hi - 1), r, position(hi + 1)) >= target);
                    for (auto j = lo + 1; valid && j < hi; ++j)
                        valid = length(at(j) - position(j)) <= 5.5f * mm &&
                            turn_cos(at(j - 1), at(j), at(j + 1)) >= target;
                    for (auto j = lo + 1; valid && j <= hi; ++j)
                        valid = fiber_edit_span(a, fit[j - lo - 1].sample, fit[j - lo].sample,
                                                j <= rail, j <= join || profile.scalp_fill);
                    if (valid) {
                        std::copy(fit.begin() + 1, fit.begin() + (hi - lo), path.begin() + lo + 1);
                        return;
                    }
                }
            }
        }
    }
}

// A residual corner on a supported fold can require moving more than one
// control. Refit a short window with shared boundary directions and accept
// it only if every changed segment stays inside the envelope.
void refit_corner_windows(const SourceAnalysis &a, RootedFiber &fiber, const FiberProfile &profile) {
    auto &path = fiber.points;
    constexpr float target_turn = .750f;
    const auto mm = a.frame.scene_mm(1.f);
    const auto pos = [&](std::size_t i) { return path[i].sample.position; };
    for (std::size_t j = 1; j + 1 < path.size(); ++j) {
        if (turn_cos(pos(j - 1), pos(j), pos(j + 1)) >= target_turn)
            continue;
        bool repaired = false;
        for (const auto &wing : {std::array{1u, 2u}, std::array{2u, 1u}, std::array{2u, 2u},
                                 std::array{2u, 3u}, std::array{3u, 2u}, std::array{3u, 3u},
                                 std::array{3u, 4u}, std::array{4u, 3u}, std::array{4u, 4u}}) {
            const auto l = j > wing[0] ? j - wing[0] : 0;
            const auto h = std::min(path.size() - 1, j + wing[1]);
            if (h - l < 2 || (l == 0 && on_part(a, path.front().sample.position)) ||
                (l < fiber.gather && h > fiber.gather) ||
                (l < fiber.surface_rail_start && h > fiber.surface_rail_start))
                continue;
            const auto p = pos(l), q = pos(h);
            const auto left = l ? unit(p - pos(l - 1)) : unit(pos(1) - p);
            const auto right = h + 1 < path.size() ? unit(pos(h + 1) - q) : unit(q - pos(h - 1));
            const auto span = length(q - p);
            std::array<float, 9> arc{};
            for (std::size_t k = l + 1; k <= h; ++k)
                arc[k - l] = arc[k - l - 1] + length(pos(k) - pos(k - 1));
            const auto old_length = arc[h - l];
            if (span < .10f * mm || span > 125.f * mm || span < .5f * old_length)
                continue;
            const bool bed = h <= fiber.gather || profile.scalp_fill;
            const bool inland = h <= fiber.surface_rail_start;
            const auto direction = unit(q - p);
            if (dot(left, direction) < -.25f || dot(right, direction) < -.25f)
                continue;
            std::array<DraftPoint, 9> fit;
            fit[0] = path[l];
            fit[h - l] = path[h];
            for (float reach : {.31f, .43f, .22f, .57f}) {
                const auto a0 = p + left * (reach * span), a1 = q - right * (reach * span);
                for (float parameter : {.65f, .33f, 0.f, 1.f}) {
                    for (std::size_t k = l + 1; k < h; ++k) {
                        const float t = std::lerp(float(k - l) / float(h - l), arc[k - l] / old_length, parameter);
                        const float s = 1.f - t;
                        fit[k - l] = path[k];
                        fit[k - l].sample.position = p * (s * s * s) + a0 * (3.f * s * s * t) +
                            a1 * (3.f * s * t * t) + q * (t * t * t);
                    }
                    const auto before = l ? pos(l - 1) : p - left * span;
                    const auto after = h + 1 < path.size() ? pos(h + 1) : q + right * span;
                    bool valid = turn_cos(before, p, fit[1].sample.position) >= target_turn &&
                        turn_cos(fit[h - l - 1].sample.position, q, after) >= target_turn;
                    for (std::size_t k = l + 1; valid && k < h; ++k) {
                        const auto x = fit[k - l].sample.position;
                        valid = length(x - pos(k)) <= (bed ? 4.5f : 7.f) * mm &&
                            turn_cos(fit[k - l - 1].sample.position, x, fit[k - l + 1].sample.position) >= target_turn;
                    }
                    for (std::size_t k = 1; valid && k <= h - l; ++k)
                        valid = fiber_edit_span(a, fit[k - 1].sample, fit[k].sample, inland, bed);
                    if (!valid)
                        continue;
                    std::copy(fit.begin() + 1, fit.begin() + (h - l), path.begin() + l + 1);
                    repaired = true;
                    break;
                }
                if (repaired)
                    break;
            }
            if (repaired)
                break;
        }
    }
}

// Use the existing follicle and emergence as interpolation constraints. A
// nonuniform partition puts controls where the launch changes direction,
// including a short tangent sample at either end of the cranial route.
void refit_gather_launch(const SourceAnalysis &a, const FiberProfile &profile, RootedFiber &fiber) {
    auto &path = fiber.points;
    const auto gather = std::size_t(fiber.gather);
    if (gather < 2 || gather > max_gather_index || gather + 1 >= path.size())
        return;
    const auto p = path.front().sample.position, q = path[gather].sample.position;
    const auto delta = q - p;
    const float mm = a.frame.scene_mm(1.f);
    const float span = length(delta);
    if (span < 1.f * mm)
        return;
    constexpr float target = .752f;
    float original_arc = 0.f;
    bool sharp = false;
    for (std::size_t j = 1; j <= gather; ++j) {
        const auto left = path[j - 1].sample.position, center = path[j].sample.position;
        original_arc += length(center - left);
        sharp |= turn_cos(left, center, path[j + 1].sample.position) < target;
    }
    if (!sharp)
        return;
    const auto root_direction = unit(path[1].sample.position - p);
    const auto exit_direction = unit(path[gather + 1].sample.position - q);
    const auto axis = unit(delta);
    const bool keep_tangent = profile.stem || on_part(a, p);
    const auto max_controls = std::min(max_gather_index, max_fiber_controls + gather -
        std::min(path.size(), max_fiber_controls));
    std::array<DraftPoint, max_gather_index + 1> prefix{};
    for (std::size_t count = std::max(gather, std::size_t(3)); count <= max_controls; ++count) {
        for (const auto launch_weight : {1.f, .82f, .62f}) {
            if (keep_tangent && launch_weight != 1.f)
                continue;
            const auto initial = unit(mix(axis, root_direction, launch_weight));
            for (const auto tangent_weight : {1.f, .82f, .65f}) {
                const auto tangent = unit(mix(axis, exit_direction, tangent_weight));
                if (dot(tangent, exit_direction) < .87f)
                    continue;
                for (const auto handles : {std::array{.37f, .34f}, std::array{.27f, .27f},
                                           std::array{.17f, .34f}, std::array{.36f, .17f},
                                           std::array{.44f, .42f}, std::array{.17f, .17f}}) {
                    const auto h0 = p + initial * (span * handles[0]);
                    const auto h1 = q - tangent * (span * handles[1]);
                    prefix[0] = path.front();
                    prefix[count] = path[gather];
                    for (std::size_t j = 1; j < count; ++j) {
                        const float t = float(j) / float(count), u = 1.f - t;
                        prefix[j] = interpolate(path.front(), path[gather], t);
                        // The first segment is the follicle jet itself.
                        prefix[j].sample.position = j == 1 ? p + initial * (span * std::min(.18f, 1.8f * handles[0] / count)) :
                            p * (u * u * u) + h0 * (3.f * u * u * t) + h1 * (3.f * u * t * t) + q * (t * t * t);
                    }
                    float arc = 0.f;
                    bool supported = true;
                    for (std::size_t j = 1; j <= count && supported; ++j) {
                        const auto prev = prefix[j - 1].sample.position, knot = prefix[j].sample.position;
                        const auto next = j < count ? prefix[j + 1].sample.position : path[gather + 1].sample.position;
                        arc += length(knot - prev);
                        supported = turn_cos(prev, knot, next) >= target &&
                            (!keep_tangent || !crosses_part(a, prev, knot)) &&
                            scalp_approach_supported(a, prev, knot);
                    }
                    if (!supported || arc < .70f * original_arc || arc > 1.10f * original_arc)
                        continue;
                    path.erase(path.begin() + 1, path.begin() + gather);
                    path.insert(path.begin() + 1, prefix.begin() + 1, prefix.begin() + count);
                    fiber.gather = std::uint32_t(count);
                    fiber.surface_rail_start += std::uint32_t(count - gather);
                    return;
                }
            }
        }
    }
}
// Fit supported shortcuts and fillets together. Each graph transition
// accounts for the controls needed to turn through its shared station.
void fit_supported_corners(const SourceAnalysis &a, const FiberProfile &profile, RootedFiber &fiber) {
    constexpr float smooth_cos = .750f;
    constexpr std::size_t reach = 12;
    const auto &path = fiber.points;
    const auto n = path.size(), gather = std::size_t(fiber.gather), rail = std::size_t(fiber.surface_rail_start);
    if (gather < 2 || gather >= rail + 1 || rail >= n || n < gather + 2)
        return;
    const float mm = a.frame.scene_mm(1.f);
    const auto position = [&](std::size_t index) { return path[index].sample.position; };
    const auto supported = [&](const DraftPoint &left, const DraftPoint &right, std::size_t end, bool crosses_rail = false) {
        const bool root_bed = end <= gather || profile.scalp_fill;
        if (end <= gather && on_part(a, path.front().sample.position) &&
            crosses_part(a, left.sample.position, right.sample.position))
            return false;
        return fiber_edit_span(a, left.sample, right.sample, end <= rail && !crosses_rail, root_bed);
    };
    struct Corner {
        std::array<DraftPoint, 3> points{};
        std::size_t count{};
        std::size_t gather_site{};
    };
    const auto round_corner = [&](std::size_t l, std::size_t j, std::size_t r) {
        const auto incoming = position(j) - position(l), outgoing = position(r) - position(j);
        const float turn = j ? dot(unit(incoming), unit(outgoing)) : 1.f;
        if (turn >= smooth_cos)
            return Corner{{path[j]}, 1, 0};
        if (turn < -.42f)
            return Corner{};
        const float left = length(incoming), right = length(outgoing);
        const float largest = std::min({.38f * left, .38f * right, 3.8f * mm});
        const bool at_gather = j == gather;
        for (const float factor : {1.f, .66f, .4f, .23f, .12f}) {
            const float trim = largest * factor;
            if (trim < .048f * mm)
                break;
            auto entry = interpolate(path[j], path[l], trim / left);
            auto exit = interpolate(path[j], path[r], trim / right);
            if (at_gather) {
                // Keep the cranial bind station fixed and rotate the two
                // handles together. Such a fillet need not move the pin.
                const auto tangent = unit(unit(incoming) + unit(outgoing));
                entry.sample.position = position(j) - tangent * (.61f * trim);
                exit.sample.position = position(j) + tangent * (.61f * trim);
            } else if (turn_cos(position(l), entry.sample.position, exit.sample.position) >= smooth_cos &&
                       turn_cos(entry.sample.position, exit.sample.position, position(r)) >= smooth_cos &&
                       supported(entry, exit, j, j == rail)) {
                return Corner{{entry, exit}, 2, 0};
            }
            auto middle = path[j];
            if (!at_gather)
                middle.sample.position = (entry.sample.position + exit.sample.position) * .25f + position(j) * .5f;
            if (turn_cos(position(l), entry.sample.position, middle.sample.position) >= smooth_cos &&
                turn_cos(entry.sample.position, middle.sample.position, exit.sample.position) >= smooth_cos &&
                turn_cos(middle.sample.position, exit.sample.position, position(r)) >= smooth_cos &&
                supported(entry, middle, j, j == rail && !at_gather) &&
                supported(middle, exit, at_gather ? j + 1 : j, j == rail))
                return Corner{{entry, middle, exit}, 3, at_gather ? 1u : 0u};
        }
        return Corner{};
    };
    struct Arrival {
        float score = std::numeric_limits<float>::infinity();
        std::size_t controls{};
        std::size_t parent{};
        std::size_t new_gather{};
        Corner corner;
    };
    thread_local std::vector<std::array<Arrival, reach + 1>> arrivals;
    arrivals.assign(n, {});
    arrivals[0][0].score = 0.f;
    for (std::size_t j = 0; j + 1 < n; ++j) {
        const auto &current = arrivals[j];
        if (std::none_of(current.begin(), current.end(), [](const Arrival &state) { return std::isfinite(state.score); }))
            continue;
        const auto next_limit = j == 0 ? 1 : std::min(n - 1, j + reach);
        for (auto r = j + 1; r <= next_limit && !(j < gather && r > gather) && !(j < rail && r > rail); ++r) {
            const auto span = position(r) - position(j);
            const float span_sq = dot(span, span);
            if (span_sq < .0023f * mm * mm)
                continue;
            float deviation = 0.f;
            for (auto k = j + 1; k < r; ++k) {
                const auto offset = position(k) - position(j);
                const float u = std::clamp(dot(offset, span) / span_sq, 0.f, 1.f);
                deviation = std::max(deviation, length(offset - span * u));
            }
            const float limit = (r <= gather ? 3.8f : profile.stem ? 1.7f : 4.8f) * mm;
            if (r > j + 1 && (deviation > limit || !supported(path[j], path[r], r)))
                continue;
            auto &destination = arrivals[r][r - j];
            for (std::size_t distance = j ? 1 : 0; distance <= std::min(j, reach); ++distance) {
                const auto &prior = current[distance];
                if (!std::isfinite(prior.score) || prior.controls + 2 > max_fiber_controls)
                    continue;
                const auto corner = round_corner(j - distance, j, r);
                if (!corner.count)
                    continue;
                const auto controls = prior.controls + corner.count;
                const auto new_gather = j == gather ? prior.controls + corner.gather_site : prior.new_gather;
                if ((j < gather && controls > max_gather_index) || new_gather > max_gather_index ||
                    controls + 1 + (j >= gather && new_gather < 3 ? 3 - new_gather : 0) > max_fiber_controls)
                    continue;
                const auto &begin = corner.points.front();
                if (j && (corner.count > 1 || prior.corner.count > 1)) {
                    const auto &end = prior.corner.points[prior.corner.count - 1];
                    if (!supported(end, begin, j))
                        continue;
                    const auto &previous = prior.corner.points[prior.corner.count > 1 ? prior.corner.count - 2 : 0];
                    const auto &after = corner.points[corner.count > 1 ? 1 : 0];
                    if ((prior.corner.count > 1 && turn_cos(previous.sample.position, end.sample.position,
                                                             begin.sample.position) < smooth_cos) ||
                        (corner.count > 1 && turn_cos(end.sample.position, begin.sample.position,
                                                       after.sample.position) < smooth_cos))
                        continue;
                }
                const float score = prior.score + float(corner.count) + .09f * deviation / mm;
                if (score < destination.score)
                    destination = {score, controls, distance, new_gather, corner};
            }
        }
    }
    std::size_t arrival = 0;
    for (std::size_t i = 1; i <= reach; ++i) {
        const auto &state = arrivals.back()[i];
        if (!std::isfinite(state.score))
            continue;
        if (state.corner.count > 1 && !supported(state.corner.points[state.corner.count - 1], path.back(), n - 1))
            continue;
        if (state.score < arrivals.back()[arrival].score)
            arrival = i;
    }
    if (!arrival)
        return;
    thread_local std::vector<DraftPoint> fitted;
    fitted.assign(1, path.back());
    const auto gather_at = arrivals.back()[arrival].new_gather;
    auto rail_from_tip = rail + 1 == n ? std::size_t(1) : 0;
    for (auto j = n - 1; j != 0;) {
        const auto &state = arrivals[j][arrival];
        j -= arrival;
        for (auto k = state.corner.count; k > 0; --k)
            fitted.push_back(state.corner.points[k - 1]);
        if (j == rail)
            rail_from_tip = fitted.size() - (rail == gather ? state.corner.gather_site : 0);
        arrival = state.parent;
    }
    if (!rail_from_tip)
        return;
    const auto rail_at = fitted.size() - rail_from_tip;
    std::reverse(fitted.begin(), fitted.end());
    for (std::size_t j = 1; j + 1 < fitted.size(); ++j)
        if (turn_cos(fitted[j - 1].sample.position, fitted[j].sample.position,
                     fitted[j + 1].sample.position) < smooth_cos)
            return;
    fiber.gather = std::uint32_t(gather_at);
    fiber.surface_rail_start = std::uint32_t(rail_at);
    fiber.points.swap(fitted);
}
// When the last cranial edge is very short, fitting the two sides of
// emergence independently can leave a sharp turn at their common knot.
void fair_emergence(const SourceAnalysis &a, RootedFiber &fiber, const FiberProfile &profile) {
    auto &path = fiber.points;
    const auto join = std::size_t(fiber.gather);
    if (join < 2 || join + 2 >= path.size())
        return;
    const float mm = a.frame.scene_mm(1.f);
    constexpr float target = .752f;
    const auto at = [&](std::size_t i) { return path[i].sample.position; };
    const auto turn = [&](std::size_t i) { return turn_cos(at(i - 1), at(i), at(i + 1)); };
    const auto begin = std::max<std::size_t>(1, join > 3 ? join - 3 : 1);
    const auto end = std::min(path.size() - 2, join + 2);
    const auto emergence = at(join);
    const bool preserve_tangent = profile.stem || on_part(a, at(0));
    const auto deviation = [&](std::size_t first, std::size_t last) {
        float cost = 0.f;
        for (auto i = first; i <= last; ++i) {
            const float excess = std::max(0.f, target - turn(i));
            cost += excess * excess;
        }
        return cost;
    };
    const auto support = [&](std::size_t i) {
        const auto &p = path[i - 1].sample, &q = path[i].sample;
        return (!preserve_tangent || i > join || !crosses_part(a, p.position, q.position)) &&
            fiber_edit_span(a, p, q, i <= fiber.surface_rail_start, i <= join || profile.scalp_fill);
    };
    for (int pass = 0; pass < 4 && deviation(begin, end) > 0.f; ++pass) {
        bool improved = false;
        for (auto j = begin; j <= end; ++j) {
            if (turn(j) >= target)
                continue;
            const auto pivot = at(j);
            const auto left = at(j - 1), right = at(j + 1);
            const float len0 = length(pivot - left), len1 = length(right - pivot);
            const auto tangent = unit(unit(pivot - left) + unit(right - pivot));
            for (const auto k : {j, j > 1 ? j - 1 : j, j + 1}) {
                if (k + 1 >= path.size() || (k == 1 && preserve_tangent) || (k == join && profile.stem))
                    continue;
                auto &sample = path[k].sample;
                const auto p = sample.position;
                const auto previous = at(k - 1), next = at(k + 1);
                const float x = length(p - previous), y = length(next - p);
                const auto balanced = mix(previous, next, x / std::max(x + y, 1e-12f));
                const auto desired = k == j ? balanced : pivot + tangent * (k < j ? -len0 : len1);
                const auto delta = desired - p;
                const float maximum = (k == join ? 1.0f : k < join ? 2.2f : 2.8f) * mm;
                const auto move = delta * std::min(1.f, maximum / std::max(length(delta), 1e-12f));
                const auto first = std::max<std::size_t>(1, k - 1);
                const auto last = std::min(k + 1, path.size() - 2);
                const float cost = deviation(first, last);
                for (const float t : {1.f, .80f, .62f, .44f, .25f}) {
                    sample.position = p + move * t;
                    if (k == join && length(sample.position - emergence) > mm) {
                        sample.position = p;
                        continue;
                    }
                    bool monotone = true;
                    for (auto i = first; i <= last; ++i)
                        monotone &= turn(i) > .020f;
                    if (monotone && deviation(first, last) < cost - 1e-6f && support(k) && support(k + 1)) {
                        improved = true;
                        break;
                    }
                    sample.position = p;
                }
            }
        }
        if (!improved)
            break;
    }
}
// Some corners can only be rounded by moving two or more neighbors at once.
// Search a small set of displacements on either side of each sharp joint.
// An arriving segment is the state because the next turn depends on it.
bool refit_corner_corridor(const SourceAnalysis &a, const FiberProfile &profile, RootedFiber &fiber) {
    auto &path = fiber.points;
    const auto n = path.size();
    const auto gather = std::size_t(fiber.gather);
    const float mm = a.frame.scene_mm(1.f);
    constexpr float target = .750f;
    const auto position = [&](std::size_t i) { return path[i].sample.position; };
    const bool part = on_part(a, position(0));
    std::vector<std::size_t> bad;
    for (std::size_t i = 1; i + 1 < n; ++i)
        if (turn_cos(position(i - 1), position(i), position(i + 1)) < target)
            bad.push_back(i);
    if (bad.empty())
        return true;
    struct Candidate {
        PathSample sample;
        float cost;
    };
    std::vector<std::vector<Candidate>> candidates(n);
    for (std::size_t i = 0; i < n; ++i)
        candidates[i].push_back({path[i].sample, 0.f});
    const auto add = [&](std::size_t i, Vec3f q) {
        if (i == 0 || i == gather || i + 1 >= n || candidates[i].size() >= 36)
            return;
        const auto initial = path[i].sample;
        const auto delta = q - initial.position;
        if (i == 1 && (part || profile.stem) && dot(unit(q - position(0)), unit(position(1) - position(0))) < .9999f)
            return;
        if (length(delta) > (profile.stem ? 2.7f : i <= gather ? 5.2f : 6.4f) * mm)
            return;
        for (const auto &entry : candidates[i])
            if (length(q - entry.sample.position) <= .06f * mm)
                return;
        auto sample = initial;
        sample.position = q;
        if (i > gather && i > fiber.surface_rail_start && initial.support.face >= 0 &&
            !fiber_probe_supported(a, q, initial.outward, a.faces[initial.support.face].component, false))
            return;
        candidates[i].push_back({sample, dot(delta, delta) / (mm * mm)});
    };
    std::vector<bool> active(n);
    for (auto j : bad) {
        const auto p = position(j), previous = position(j - 1), next = position(j + 1);
        const float left = length(p - previous), right = length(next - p);
        const auto tangent = unit(unit(p - previous) + unit(next - p));
        for (auto k = std::max<std::size_t>(1, j > 2 ? j - 2 : 1); k <= j + 2 && k + 1 < n; ++k)
            active[k] = true;
        for (const float amount : {.30f, .55f, .80f, 1.f}) {
            add(j - 1, mix(previous, p - tangent * left, amount));
            add(j + 1, mix(next, p + tangent * right, amount));
        }
    }
    for (std::size_t i = 1; i + 1 < n; ++i) {
        if (!active[i] || i == gather)
            continue;
        const auto p = position(i), before = position(i - 1), after = position(i + 1);
        const float h0 = length(p - before), h1 = length(after - p);
        const auto target_point = mix(before, after, h0 / std::max(h0 + h1, 1e-12f));
        const auto side = unit(cross(unit(after - before), path[i].sample.outward));
        for (const float amount : {.26f, .50f, .76f, 1.f}) {
            const auto q = mix(p, target_point, amount);
            add(i, mix(p, before, .52f * amount));
            add(i, mix(p, after, .52f * amount));
            add(i, q);
            add(i, q + side * (.72f * mm));
            add(i, q - side * (.72f * mm));
            if (i > gather) {
                const auto normal = path[i].sample.outward;
                const auto face = path[i].sample.support.face;
                const auto component = face >= 0 ? a.faces[face].component : invalid_id;
                if (const auto hit = nearest_exterior(a, q, 6.5f * mm, {normal, .28f, component}))
                    add(i, hit->position + hit->normal * (1.4f * mm));
            }
        }
    }
    struct Arrival {
        float cost = std::numeric_limits<float>::infinity();
        std::size_t previous{};
    };
    std::vector<std::vector<Arrival>> states(n);
    states[0].resize(1);
    states[0][0].cost = 0.f;
    for (std::size_t i = 1; i < n; ++i) {
        const auto &from = candidates[i - 1];
        const auto &to = candidates[i];
        const auto &last = i > 1 ? candidates[i - 2] : candidates[0];
        states[i].resize(from.size() * to.size());
        bool reachable = false;
        for (std::size_t j = 0; j < from.size(); ++j) {
            const auto &left = from[j].sample;
            for (std::size_t k = 0; k < to.size(); ++k) {
                const auto &right = to[k].sample;
                if (length(right.position - left.position) < .055f * mm)
                    continue;
                auto &best = states[i][k * from.size() + j];
                for (std::size_t l = 0; l < last.size(); ++l) {
                    const auto &prior = states[i - 1][j * last.size() + l];
                    const float cost = prior.cost + to[k].cost;
                    if (cost >= best.cost || (i > 1 && turn_cos(last[l].sample.position, left.position, right.position) < target))
                        continue;
                    best = {cost, l};
                }
                if (!std::isfinite(best.cost))
                    continue;
                if ((j || k) && ((part && i <= gather && crosses_part(a, left.position, right.position)) ||
                    !fiber_edit_span(a, left, right, i <= fiber.surface_rail_start, i <= gather || profile.scalp_fill))) {
                    best = {};
                    continue;
                }
                reachable = true;
            }
        }
        if (!reachable)
            return false;
    }
    const auto &last = states.back();
    const auto best = std::min_element(last.begin(), last.end(), [](const auto &left, const auto &right) {
        return left.cost < right.cost;
    });
    std::size_t j = std::size_t(best - last.begin()), k = 0;
    for (std::size_t i = n - 1; i; --i) {
        path[i].sample = candidates[i][k].sample;
        const auto previous = states[i][k * candidates[i - 1].size() + j].previous;
        k = j;
        j = previous;
    }
    return true;
}
// A submillimetre step can carry most of the curvature of an otherwise
// smooth run. Collapse the cluster only when its replacement is supported
// and its two boundary turns are still smooth.
void merge_micro_steps(const SourceAnalysis &a, const FiberProfile &profile, RootedFiber &fiber) {
    auto &path = fiber.points;
    const float mm = a.frame.scene_mm(1.f);
    constexpr float smooth_cos = .750f;
    const bool hold_jet = profile.stem || on_part(a, path.front().sample.position);
    const auto p = [&](std::size_t i) { return path[i].sample.position; };
    const auto support = [&](const PathSample &from, const PathSample &to, std::size_t end) {
        return (!hold_jet || end > fiber.gather || !crosses_part(a, from.position, to.position)) &&
            fiber_edit_span(a, from, to, end <= fiber.surface_rail_start, end <= fiber.gather || profile.scalp_fill);
    };
    for (int pass = 0; pass < 3; ++pass) {
        bool changed = false;
        for (std::size_t j = 1; j + 1 < path.size(); ++j) {
            const float bend = turn_cos(p(j - 1), p(j), p(j + 1));
            const bool proximal = j < fiber.gather && fiber.gather > max_gather_index;
            const bool budget = path.size() > max_fiber_controls;
            if (bend >= smooth_cos && !proximal && !budget)
                continue;
            const float short_side = std::min(length(p(j) - p(j - 1)), length(p(j + 1) - p(j)));
            if (short_side > .80f * mm && !proximal && !budget)
                continue;
            bool repaired = false;
            for (const auto window : {std::array{1u, 1u}, std::array{2u, 1u}, std::array{1u, 2u},
                                      std::array{2u, 2u}, std::array{3u, 2u}, std::array{2u, 3u}}) {
                const auto lo = j > window[0] ? j - window[0] : 0;
                const auto hi = std::min(path.size() - 1, j + window[1]);
                if ((hold_jet && lo == 0) || (lo < fiber.gather && hi > fiber.gather) ||
                    (lo < fiber.surface_rail_start && hi > fiber.surface_rail_start) ||
                    (hi <= fiber.gather && fiber.gather < hi - lo + 2) || path.size() - (hi - lo - 1) < 18)
                    continue;
                const auto l = p(lo), r = p(hi);
                const auto span = r - l;
                const float len = length(span);
                if (len < .08f * mm || (!budget && !proximal && len > 35.f * mm) ||
                    (lo && turn_cos(p(lo - 1), l, r) < smooth_cos) ||
                    (hi + 1 < path.size() && turn_cos(l, r, p(hi + 1)) < smooth_cos))
                    continue;
                const auto axis = span * (1.f / len);
                const float limit = (budget || proximal ? 3.5f : 2.f) * mm;
                bool traces_lock = true;
                for (auto k = lo + 1; k < hi; ++k) {
                    const auto x = p(k) - l;
                    traces_lock &= length(x - axis * std::clamp(dot(x, axis), 0.f, len)) <= limit;
                }
                if (!traces_lock || !support(path[lo].sample, path[hi].sample, hi))
                    continue;
                const auto removed = std::uint32_t(hi - lo - 1);
                path.erase(path.begin() + lo + 1, path.begin() + hi);
                if (hi <= fiber.gather)
                    fiber.gather -= removed;
                if (hi <= fiber.surface_rail_start)
                    fiber.surface_rail_start -= removed;
                j = lo;
                changed = repaired = true;
                break;
            }
            if (repaired || short_side > .80f * mm)
                continue;
            // Keep the station when eliminating it would bypass the rail.
            // Instead, move one handle a fraction of a millimetre.
            for (const auto k : {j, j > 1 ? j - 1 : j, j + 1}) {
                if ((hold_jet && k == 1) || k == fiber.gather || k + 1 >= path.size())
                    continue;
                const auto original = p(k), before = p(k - 1), after = p(k + 1);
                const float d0 = length(original - before), d1 = length(after - original);
                const auto delta = mix(before, after, d0 / std::max(d0 + d1, 1e-12f)) - original;
                const auto displacement = delta * std::min(1.f, .8f * mm / std::max(length(delta), 1e-12f));
                auto moved = path[k].sample;
                for (const float t : {1.f, .77f, .53f, .30f}) {
                    const auto q = moved.position = original + displacement * t;
                    if (turn_cos(before, q, after) < smooth_cos ||
                        (k > 1 && turn_cos(p(k - 2), before, q) < smooth_cos) ||
                        (k + 2 < path.size() && turn_cos(q, after, p(k + 2)) < smooth_cos) ||
                        !support(path[k - 1].sample, moved, k) || !support(moved, path[k + 1].sample, k + 1))
                        continue;
                    path[k].sample = moved;
                    changed = repaired = true;
                    break;
                }
                if (repaired)
                    break;
            }
        }
        if (!changed)
            break;
    }
}
// Refit an unsupported run as a group. Project neighboring stations to
// the measured sheet together, testing the joins to both fixed handles.
void refit_unsupported_runs(const SourceAnalysis &a, RootedFiber &fiber, const FiberProfile &profile) {
    if (profile.scalp_fill)
        return;
    auto &path = fiber.points;
    const auto n = path.size(), gather = std::size_t(fiber.gather), rail = std::size_t(fiber.surface_rail_start);
    if (n < gather + 3)
        return;
    const float mm = a.frame.scene_mm(1.f);
    constexpr float smooth_cos = .750f;
    const auto supported = [&](const PathSample &p, const PathSample &q, std::size_t end) {
        return fiber_edit_span(a, p, q, end <= rail, end <= gather);
    };
    const auto valid = [&](std::size_t i) {
        return supported(path[i - 1].sample, path[i].sample, i);
    };
    struct Candidate {
        PathSample sample;
        float cost;
    };
    struct Arrival {
        float cost{std::numeric_limits<float>::infinity()};
        std::size_t previous{};
    };
    const auto refit = [&](std::size_t first, std::size_t last) {
        const auto count = last + 1 - first;
        std::vector<std::vector<Candidate>> stations(count);
        for (std::size_t j = first; j <= last; ++j) {
            const auto &sample = path[j].sample;
            auto &choices = stations[j - first];
            choices.push_back({sample, 0.f});
            if (j == first || j == last || j == gather)
                continue;
            const auto add = [&](PathSample q) {
                const auto delta = q.position - sample.position;
                const float movement = length(delta);
                if (movement < .09f * mm || movement > 19.f * mm || !cavity_clear(a, sample.position, q.position))
                    return;
                if (std::any_of(choices.begin(), choices.end(), [&](const Candidate &entry) {
                    return length(entry.sample.position - q.position) < .10f * mm;
                }))
                    return;
                choices.push_back({q, dot(delta, delta) / (mm * mm)});
            };
            const auto p = path[j - 1].sample.position, q = path[j + 1].sample.position;
            const float before = length(sample.position - p), after = length(q - sample.position);
            const auto fair = mix(p, q, before / std::max(before + after, 1e-12f));
            const auto component = sample.support.face >= 0 ? a.faces[sample.support.face].component : invalid_id;
            const auto limits = SurfaceFilter{sample.outward, .28f, component};
            for (const auto target : {sample.position, mix(sample.position, fair, .65f),
                                      mix(sample.position, p, .28f), mix(sample.position, q, .28f), fair}) {
                auto moved = sample;
                moved.position = target;
                add(moved);
                const auto hit = nearest_exterior(a, target, 19.f * mm, limits);
                if (!hit)
                    continue;
                for (const float inset : {.25f, 1.20f, 2.25f}) {
                    const auto seated = hit->position - hit->normal * (inset * mm);
                    add({seated, hit->normal, hit->ref});
                    moved.position = mix(target, seated, .65f);
                    add(moved);
                }
            }
        }
        std::vector<std::vector<Arrival>> arrivals(count);
        arrivals[0].resize(1);
        arrivals[0][0].cost = 0.f;
        for (std::size_t i = 1; i < count; ++i) {
            const auto &from = stations[i - 1], &to = stations[i];
            const auto &prefix = i < 2 ? stations.front() : stations[i - 2];
            auto &next = arrivals[i];
            next.resize(from.size() * to.size());
            bool reachable = false;
            for (std::size_t j = 0; j < from.size(); ++j)
                for (std::size_t k = 0; k < to.size(); ++k) {
                    const auto &left = from[j].sample, &right = to[k].sample;
                    const auto end = first + i;
                    if (length(right.position - left.position) < .055f * mm ||
                        (i == 1 && first && turn_cos(path[first - 1].sample.position, left.position, right.position) < smooth_cos) ||
                        (end == last && end + 1 < n && turn_cos(left.position, right.position, path[end + 1].sample.position) < smooth_cos))
                        continue;
                    auto &best = next[k * from.size() + j];
                    for (std::size_t l = 0; l < prefix.size(); ++l) {
                        const float cost = arrivals[i - 1][j * prefix.size() + l].cost + to[k].cost;
                        if (cost >= best.cost || (i > 1 && turn_cos(prefix[l].sample.position, left.position, right.position) < smooth_cos))
                            continue;
                        best = {cost, l};
                    }
                    if (std::isfinite(best.cost) && supported(left, right, end))
                        reachable = true;
                    else
                        best = {};
                }
            if (!reachable)
                return false;
        }
        const auto &end = arrivals.back();
        const auto best = std::min_element(end.begin(), end.end(), [](Arrival u, Arrival v) { return u.cost < v.cost; });
        std::size_t j = best - end.begin(), k = 0;
        for (std::size_t i = count - 1; i; --i) {
            path[first + i].sample = stations[i][k].sample;
            const auto previous = arrivals[i][k * stations[i - 1].size() + j].previous;
            k = j;
            j = previous;
        }
        return true;
    };
    for (auto j = gather + 1; j < n; ++j) {
        if (valid(j))
            continue;
        auto end = j + 1;
        while (end < n && !valid(end))
            ++end;
        for (const auto padding : {1u, 2u, 3u}) {
            const auto from = j > gather + padding ? j - 1 - padding : gather;
            const auto to = std::min(n - 1, end - 1 + padding);
            if (to > from + 1 && to <= from + 21 && refit(from, to))
                break;
        }
        j = end - 1;
    }
}
// Split an existing straight span to meet the minimum station count
// without creating a bend or moving the emergence.
void ensure_station_floor(RootedFiber &fiber) {
    auto &path = fiber.points;
    while (fiber.gather < 3 || path.size() < 18) {
        if (path.size() >= max_fiber_controls)
            return;
        const bool gather = fiber.gather < 3;
        const auto begin = gather ? 1u : fiber.gather + 1;
        const auto end = gather ? fiber.gather + 1 : path.size();
        std::size_t longest = begin;
        float span = 0.f;
        for (auto j = std::size_t(begin); j < end; ++j) {
            const auto d = length(path[j].sample.position - path[j - 1].sample.position);
            if (d > span) {
                span = d;
                longest = j;
            }
        }
        if (span <= 1e-8f)
            return;
        auto point = interpolate(path[longest - 1], path[longest], .5f);
        path.insert(path.begin() + longest, point);
        if (longest <= fiber.gather)
            ++fiber.gather;
        if (longest <= fiber.surface_rail_start)
            ++fiber.surface_rail_start;
    }
}
bool compact_authored_entry(const SourceAnalysis &a, ScalpPin pin, RootedFiber &fiber) {
    auto &path = fiber.points;
    const float mm = a.frame.canonical_mm(1.f);
    const auto remove = [&](std::size_t i) {
        path.erase(path.begin() + i);
        fiber.authored_shell_entry -= i < fiber.authored_shell_entry;
        fiber.gather -= i < fiber.gather;
        fiber.surface_rail_start = fiber.gather;
    };
    // Preserve the first free control and both measured handoffs. Remove
    // small redundant steps first and use the ordinary support checks beyond
    // the entry. The whole resulting prefix is checked again below.
    for (;;) {
        const bool proximal_budget = fiber.gather > max_gather_index;
        const bool total_budget = path.size() > max_fiber_controls;
        std::size_t best = path.size();
        float best_error = .9f * mm;
        for (std::size_t i = 2; i + 1 < path.size(); ++i) {
            if (i == fiber.authored_shell_entry || i == fiber.gather || (proximal_budget && i > fiber.gather))
                continue;
            const auto &left = path[i - 1].sample;
            const auto &right = path[i + 1].sample;
            const auto p = path[i].sample.position;
            const auto delta = right.position - left.position;
            const float span = length(delta);
            const float short_step = std::min(length(p - left.position), length(right.position - p));
            if ((!proximal_budget && !total_budget && (i < fiber.gather || short_step >= 2.015f * mm)) ||
                span < .055f * mm || (i > fiber.gather && (span < 2.015f * mm || span > 25.95f * mm)))
                continue;
            const auto direction = delta * (1.f / span);
            const auto creates_corner = [&](Vec3f before, Vec3f after) {
                return dot(unit(before), unit(after)) < .744f;
            };
            if (creates_corner(left.position - path[i - 2].sample.position, delta) ||
                (i + 2 < path.size() && creates_corner(delta, path[i + 2].sample.position - right.position)))
                continue;
            const float error = length(p - left.position - direction * std::clamp(dot(p - left.position, direction), 0.f, span));
            if (error >= best_error)
                continue;
            if (i > fiber.authored_shell_entry && !fiber_edit_span(a, left, right, i < fiber.gather, i < fiber.gather))
                continue;
            best = i;
            best_error = error;
        }
        if (best == path.size()) {
            if (proximal_budget || total_budget)
                return false;
            break;
        }
        remove(best);
    }
    return authored_root_prefix_supported(a, pin, std::span(path).first(fiber.authored_shell_entry + 1));
}

void finish_compacted_fiber(const SourceAnalysis &a, const FiberProfile &profile, RootedFiber &fiber) {
    refit_corner_windows(a, fiber, profile);
    fair_fixed_handoff(a, fiber, profile);
    fair_crown_handoff(a, fiber, profile);
    merge_micro_steps(a, profile, fiber);
    const auto needs_fit = [&] {
        const auto &p = fiber.points;
        for (std::size_t j = 1; j + 1 < p.size(); ++j)
            if (turn_cos(p[j-1].sample.position, p[j].sample.position, p[j+1].sample.position) < .749f)
                return true;
        return false;
    };
    if (needs_fit() || fiber.gather > max_gather_index || fiber.points.size() > max_fiber_controls) {
        refit_gather_launch(a, profile, fiber);
        fair_emergence(a, fiber, profile);
        if (needs_fit())
            refit_unsupported_runs(a, fiber, profile);
        if (needs_fit())
            refit_corner_corridor(a, profile, fiber);
        if (needs_fit() || fiber.gather > max_gather_index || fiber.points.size() > max_fiber_controls)
            fit_supported_corners(a, profile, fiber);
    }
    ensure_station_floor(fiber);
}
} // namespace

void geodesic_detail::compact_fiber(const SourceAnalysis &a, const SolveOptions &o, const FiberProfile &profile,
                   RootedFiber &fiber) {
    if (fiber.authored_shell_entry)
        return; // The entry and hidden approach have already been compacted and checked.
    if (!profile.stem)
        locate_gather_exit(a, fiber);
    shorten_repeated_runs(a, fiber, profile);
    seat_fiber(a, fiber, profile);
    if (!profile.stem)
        return;
    fair_fiber(a, fiber, profile, false);
    const auto &points = fiber.points;
    const auto n = points.size(), gather = std::size_t(fiber.gather);
    const auto rail = std::size_t(fiber.surface_rail_start);
    const float mm = a.frame.scene_mm(1.f);
    const auto p = [&](std::size_t i) { return points[i].sample.position; };
    const auto supported = [&](std::size_t l, std::size_t r) {
        return fiber_edit_span(a, points[l].sample, points[r].sample, r <= rail, r <= gather || profile.scalp_fill);
    };
    struct Control {
        std::size_t previous, next;
        std::uint32_t revision{};
        bool fixed{};
    };
    struct Removal {
        float error;
        std::size_t index;
        std::uint32_t revision;
        bool operator<(const Removal &other) const {
            return std::pair{error, index} > std::pair{other.error, other.index};
        }
    };
    thread_local std::vector<Control> controls;
    thread_local std::vector<float> arc;
    controls.resize(n);
    arc.resize(n);
    arc[0] = 0.f;
    float turning = 0.f;
    for (std::size_t i = 0; i < n; ++i) {
        controls[i] = {i ? i - 1 : 0, std::min(i + 1, n - 1), 0,
                       i < 2 || i + 1 == n || i == gather || i == rail};
        if (i)
            arc[i] = arc[i - 1] + length(p(i) - p(i - 1));
        if (i > gather && i + 1 < n)
            turning += std::max(0.f, length(unit(p(i) - p(i - 1)) - unit(p(i + 1) - p(i))) - .18f);
    }
    const float extent = (arc.back() - arc[gather]) / std::max(mm, .95f * a.frame.canonical_mm(1.f));
    const float length_budget = 19.2f + .038f * std::min(180.f, extent) + .023f * std::max(0.f, extent - 180.f);
    auto target = std::size_t(std::clamp(std::round(float(o.points_per_curve) / 32.f *
                                                        (length_budget + .27f * turning)),
                                              profile.stem ? 35.f : 22.f, profile.stem ? 36.f : 44.f));
    if (profile.stem) {
        // Preserve the tight convex turn where a raised ribbon leaves its
        // attachment. The long loose locks use the regular length budget.
        target = std::max(target, std::size_t(40));
    }
    const auto gather_target = std::size_t(std::clamp(std::round(3.f + arc[gather] / (13.f * mm)), 3.f, 6.f));
    const auto shortcut_score = [&](std::size_t l, std::size_t r) {
        const auto left = controls[l].previous, right = controls[r].next;
        const auto delta = p(r) - p(l);
        const float d2 = std::max(dot(delta, delta), 1e-20f);
        float deviation = 0.f;
        for (auto j = l + 1; j < r; ++j) {
            const auto offset = p(j) - p(l);
            const float u = std::clamp(dot(offset, delta) / d2, 0.f, 1.f);
            deviation = std::max(deviation, length(offset - delta * u));
        }
        const auto joint = std::min(l ? turn_cos(p(left), p(l), p(r)) : 1.f,
                                    r + 1 < n ? turn_cos(p(l), p(r), p(right)) : 1.f);
        const float span = arc[r] - arc[l];
        const float penalty = 110.f * mm * std::max(0.f, .84f - joint);
        return std::pair{deviation + .075f * span + .24f * std::max(0.f, span - std::sqrt(d2)) + penalty, joint};
    };
    auto count = n, prefix = gather;
    auto erase_span = [&](std::size_t l, std::size_t r) {
        std::size_t removed = 0;
        for (auto j = controls[l].next; j < r; j = controls[j].next) {
            controls[j].fixed = true;
            ++removed;
        }
        controls[l].next = r;
        controls[r].previous = l;
        count -= removed;
        return removed;
    };
    auto reduce = [&](std::size_t begin, std::size_t end, std::size_t budget, std::size_t &remaining) {
        if (remaining <= budget)
            return;
        thread_local std::vector<Removal> queue;
        queue.clear();
        auto enqueue = [&](std::size_t i) {
            if (i < begin || i >= end || controls[i].fixed)
                return;
            auto &control = controls[i];
            const auto [score, joint] = shortcut_score(control.previous, control.next);
            ++control.revision;
            // Cavity routing already resolved reversals in the dense path.
            // Avoid introducing a new one at either end of a replacement chord.
            if (joint >= .84f) {
                queue.push_back({score, i, control.revision});
                std::push_heap(queue.begin(), queue.end());
            }
        };
        for (auto i = begin; i < end; ++i)
            enqueue(i);
        while (remaining > budget && !queue.empty()) {
            const auto next = queue.front();
            std::pop_heap(queue.begin(), queue.end());
            queue.pop_back();
            const auto i = next.index;
            auto &control = controls[i];
            if (control.fixed || control.revision != next.revision)
                continue;
            const auto l = control.previous, r = control.next;
            if (!supported(l, r))
                continue;
            remaining -= erase_span(l, r);
            for (auto k : {controls[l].previous, l, r, controls[r].next})
                enqueue(k);
        }
    };
    reduce(2, gather, gather_target, prefix);
    auto exterior = count - prefix - 1;
    const auto exterior_budget = std::clamp<std::size_t>(target > prefix + 1 ? target - prefix - 1 : 0, 16, 45);
    reduce(gather + 1, n - 1, exterior_budget, exterior);
    // A sawtooth may have no legal one-knot shortcut, even though a chord
    // through the whole local run is smooth. Revisit those runs as a unit.
    while (count > 49 || prefix > 6) {
        std::size_t left = 0, right = 0;
        float best = std::numeric_limits<float>::infinity();
        const bool proximal = prefix > 6;
        for (auto l = proximal ? 1 : gather; l + 2 < n; l = controls[l].next) {
            if (proximal && l >= gather)
                break;
            auto r = controls[l].next;
            for (int width = 1; width <= 8 && r + 1 < n && !controls[r].fixed; ++width) {
                r = controls[r].next;
                const auto [score, joint] = shortcut_score(l, r);
                const float rank = score / std::sqrt(float(width));
                if (joint >= .75f && rank < best && supported(l, r)) {
                    best = rank;
                    left = l;
                    right = r;
                }
            }
        }
        if (!right)
            break;
        const auto removed = erase_span(left, right);
        if (proximal)
            prefix -= removed;
    }
    thread_local std::vector<DraftPoint> result;
    result.clear();
    result.reserve(std::max<std::size_t>(count, 52));
    auto recording_rail = true;
    const auto append = [&](auto i) {
        if (i == gather)
            fiber.gather = std::uint32_t(result.size());
        if (recording_rail && i >= rail) {
            fiber.surface_rail_start = std::uint32_t(result.size());
            recording_rail = false;
        }
        result.push_back(points[i]);
    };
    std::vector<std::size_t> alternative;
    std::size_t corners = 0;
    if (count >= 44) {
        for (auto j = controls[gather].next; j + 1 < n; j = controls[j].next)
            corners += turn_cos(p(controls[j].previous), p(j), p(controls[j].next)) < .714f;
    }
    if (count + corners > 51 || prefix > 6) {
        alternative = find_compact_route(a, points, arc, gather, rail, profile, 50, .750f);
        if (alternative.empty() && count + corners > max_fiber_controls)
            alternative = find_compact_route(a, points, arc, gather, rail, profile, max_fiber_controls, .750f, false);
        if (alternative.empty() && (count > max_fiber_controls || prefix > max_gather_index)) {
            // Refit off-sheet samples inward before attempting the same
            // strand again. Each proposed shortcut still needs a witness.
            auto reseated = fiber;
            seat_remaining_spans(a, reseated, profile);
            fair_fiber(a, reseated, profile, false);
            alternative = find_compact_route(a, reseated.points, arc, gather, rail, profile, max_fiber_controls, .750f, false);
            if (!alternative.empty())
                std::copy(reseated.points.begin(), reseated.points.end(), fiber.points.begin());
        }
    }
    if (alternative.empty()) {
        for (std::size_t i = 0;; i = controls[i].next) {
            append(i);
            if (i + 1 == n)
                break;
        }
    } else {
        for (const auto i : alternative)
            append(i);
    }
    fiber.points.swap(result);
    seat_remaining_spans(a, fiber, profile, true);
    fair_fiber(a, fiber, profile, true);

    // Eliminate the remaining corners with a local constrained adjustment.
    // In a narrow fold the best site to move can be one of the two handles
    // rather than the actual pivot.
    for (int pass = 0; pass < 3; ++pass) {
        auto &path = fiber.points;
        const auto pos = [&](std::size_t i) { return path[i].sample.position; };
        for (std::size_t j = 1; j + 1 < path.size(); ++j) {
            if (turn_cos(pos(j - 1), pos(j), pos(j + 1)) >= .715f)
                continue;
            const auto turn = [&](std::size_t k) { return turn_cos(pos(k - 1), pos(k), pos(k + 1)); };
            for (auto k : {j, j + 1, j - 1}) {
                if (k < 2 || k + 1 >= path.size() || k == fiber.gather || k == fiber.surface_rail_start)
                    continue;
                const auto previous = pos(k - 1), original = pos(k), next = pos(k + 1);
                const auto h0 = length(original - previous), h1 = length(next - original);
                Vec3f target;
                if (k == j) {
                    target = mix(previous, next, h0 / (h0 + h1));
                } else {
                    const auto axis = unit(unit(pos(j) - pos(j - 1)) + unit(pos(j + 1) - pos(j)));
                    target = pos(j) + axis * (k < j ? -h1 : h0);
                }
                const auto delta = target - original;
                const auto limit = 8.f * mm;
                const auto move = delta * std::min(1.f, limit / std::max(length(delta), 1e-10f));
                const auto first = std::max<std::size_t>(1, k - 1);
                const auto last = std::min(k + 1, path.size() - 2);
                std::array<float, 3> prior{};
                for (auto i = first; i <= last; ++i)
                    prior[i - first] = turn(i);
                auto &sample = path[k].sample;
                for (float t : {.95f, .78f, .57f, .36f, .20f}) {
                    sample.position = original + move * t;
                    const auto previous_joint = prior[j - first];
                    const auto required_gain = std::min(.04f, .715f - previous_joint);
                    auto improves = turn(j) >= previous_joint + required_gain;
                    for (auto i = first; i <= last; ++i)
                        improves &= turn(i) >= std::max(.025f, std::min(prior[i - first] - .006f, .715f));
                    if (improves && fiber_edit_span(a, path[k - 1].sample, sample, k <= fiber.surface_rail_start,
                                                    k <= fiber.gather || profile.scalp_fill) &&
                        fiber_edit_span(a, sample, path[k + 1].sample, k < fiber.surface_rail_start,
                                        k < fiber.gather || profile.scalp_fill))
                        break;
                    sample.position = original;
                }
                if (turn(j) >= .715f)
                    break;
            }
        }
    }

    // Keep an exact root, first tangent and emergence. Split sharp corners
    // inside the measured corridor, borrowing controls from flatter runs.
    auto &path = fiber.points;
    constexpr float rounded_cos = .750f;
    const bool protect_launch = profile.stem || on_part(a, path.front().sample.position);
    const auto position = [&](std::size_t j) { return path[j].sample.position; };
    const auto fixed = [&](std::size_t j) {
        return (j == 1 && protect_launch) || j == fiber.gather || j == fiber.surface_rail_start;
    };
    const auto supports = [&](const DraftPoint &p, const DraftPoint &q, std::size_t end) {
        return fiber_edit_span(a, p.sample, q.sample, end <= fiber.surface_rail_start,
                               end <= fiber.gather || profile.scalp_fill);
    };
    const auto supports_fillet = [&](const DraftPoint &p, const DraftPoint &q, std::size_t end) {
        if (supports(p, q, end))
            return true;
        const auto from = p.sample.position, to = q.sample.position;
        const float chord = length(to - from);
        const auto left = p.sample.support.face, right = q.sample.support.face;
        if (chord > 11.f * mm || (left < 0 && right < 0) || !cavity_clear(a, from, to))
            return false;
        const auto component = a.faces[right >= 0 ? right : left].component;
        if (left >= 0 && a.faces[left].component != component)
            return false;
        // A thin blade can present its reverse wall at a short turning
        // station. Prove the entire bevel is within the same mesh sheet,
        // using the distance bound between consecutive midpoint probes.
        const int tests = std::max(1, int(std::ceil(chord / (1.5f * mm))));
        const float reach = 3.8f * mm - .5f * chord / tests;
        for (int j = 0; j < tests; ++j)
            if (!has_exterior_within(a, mix(from, to, (j + .5f) / tests), reach, {{}, -1.f, component}))
                return false;
        return true;
    };
    const auto remove = [&](std::size_t j) {
        if (j < fiber.gather)
            --fiber.gather;
        if (j < fiber.surface_rail_start)
            --fiber.surface_rail_start;
        path.erase(path.begin() + j);
    };
    const auto can_remove = [&](std::size_t j, float turn) {
        if (!j || path.size() <= 4 || j + 1 >= path.size() || fixed(j) || (j < fiber.gather && fiber.gather <= 2))
            return false;
        const auto prev = position(j - 1), next = position(j + 1);
        return length(next - prev) > .07f * mm &&
            (j == 1 || turn_cos(position(j - 2), prev, next) >= turn) &&
            (j + 2 == path.size() || turn_cos(prev, next, position(j + 2)) >= turn) &&
            supports(path[j - 1], path[j + 1], j + 1);
    };
    const auto borrow = [&](std::size_t begin, std::size_t end, std::size_t avoid, float turn) {
        std::size_t best = path.size();
        float smallest = std::numeric_limits<float>::infinity();
        for (auto k = begin; k < end; ++k) {
            if (k + 2 >= avoid && k <= avoid + 2)
                continue;
            const auto q = position(k), p = position(k - 1), r = position(k + 1);
            const auto v = r - p;
            const auto length_sq = dot(v, v);
            if (length_sq < 1e-14f)
                continue;
            const auto delta = q - p;
            const auto deviation = length(delta - v * std::clamp(dot(delta, v) / length_sq, 0.f, 1.f));
            const auto cost = deviation + .034f * std::sqrt(length_sq);
            const float limit = (turn < .1f && k < fiber.surface_rail_start ? 5.5f : 3.f) * mm;
            if (deviation <= limit && cost < smallest && can_remove(k, turn)) {
                best = k;
                smallest = cost;
            }
        }
        return best;
    };
    while (path.size() > max_fiber_controls || fiber.gather > max_gather_index) {
        const bool proximal = fiber.gather > max_gather_index;
        const auto k = borrow(proximal ? 1 : fiber.gather + 1,
                              proximal ? fiber.gather : path.size() - 1, 0, .75f);
        if (k != path.size()) {
            remove(k);
            continue;
        }
        // A pair of short zigzag controls can block either individual
        // deletion. Fit the pair together, using the same two span proofs.
        std::size_t merged = path.size();
        DraftPoint replacement{};
        float best = std::numeric_limits<float>::infinity();
        const auto begin = proximal ? 2 : std::size_t(fiber.gather + 1);
        const auto end = proximal ? std::size_t(fiber.gather) : path.size() - 1;
        const auto deviation = [](Vec3f a, Vec3f b, Vec3f p) {
            const auto span = b - a, offset = p - a;
            const auto t = std::clamp(dot(span, offset) / dot(span, span), 0.f, 1.f);
            return length(offset - span * t);
        };
        for (auto j = begin; j + 1 < end; ++j) {
            if (fixed(j) || fixed(j + 1))
                continue;
            const auto p = position(j - 1), r = position(j + 2);
            const auto centre = interpolate(path[j], path[j + 1], .5f);
            const auto left = position(j), right = position(j + 1);
            const auto h0 = length(left - p), h1 = length(right - left), h2 = length(r - right);
            const auto middle = mix(p, r, (h0 + .5f * h1) / (h0 + h1 + h2));
            for (const float u : {.50f, .25f, .75f, 0.f, 1.f, -.45f, 1.45f}) {
                const auto original = mix(left, right, u);
                for (const float amount : {0.f, .24f, .48f, .72f, 1.f}) {
                    auto candidate = centre;
                    const auto q = candidate.sample.position = mix(original, middle, amount);
                    const float minimum = std::min({turn_cos(position(j - 2), p, q), turn_cos(p, q, r),
                        j + 3 < path.size() ? turn_cos(q, r, position(j + 3)) : 1.f});
                    if (minimum < .75f || std::min(length(q - p), length(r - q)) < .07f * mm)
                        continue;
                    const auto error = std::max(deviation(p, q, left), deviation(q, r, right));
                    const auto cost = error + .05f * (length(q - p) + length(r - q));
                    if (error <= 4.f * mm && cost < best && supports(path[j - 1], candidate, j) &&
                        supports(candidate, path[j + 2], j + 2)) {
                        best = cost;
                        merged = j;
                        replacement = candidate;
                    }
                }
            }
        }
        if (merged == path.size())
            break;
        path[merged] = replacement;
        remove(merged + 1);
    }
    for (int pass = 0; pass < 2; ++pass) {
        bool changed = false;
        for (std::size_t j = 1; j + 1 < path.size(); ++j) {
            const auto prev = path[j - 1], pivot = path[j], next = path[j + 1];
            const auto p = prev.sample.position, q = pivot.sample.position, r = next.sample.position;
            const auto turn = turn_cos(p, q, r);
            if (turn >= rounded_cos)
                continue;
            if (can_remove(j, rounded_cos)) {
                remove(j);
                --j;
                changed = true;
                continue;
            }
            // A very short handle beside a sharp joint may be the only
            // obstacle to a smooth turn. The anchored station stays exact.
            bool collapsed = false;
            for (const auto k : {j - 1, j + 1}) {
                if (k >= 2 && k + 1 < path.size() && length(position(k) - q) <= 2.2f * mm &&
                    can_remove(k, rounded_cos)) {
                    remove(k);
                    j -= k < j;
                    changed = collapsed = true;
                    break;
                }
            }
            if (collapsed)
                continue;
            const bool anchored = fixed(j);
            if (anchored && j >= fiber.gather && path.size() + 2 <= max_fiber_controls) {
                bool rounded = false;
                const float span = length(r - q);
                const auto incoming = unit(q - p), outgoing = unit(r - q);
                const auto first = unit(mix(incoming, outgoing, .38f));
                const auto second = unit(mix(incoming, outgoing, .70f));
                for (float size : {1.2f, .55f, .23f, .085f}) {
                    const float step = std::min(size * mm, .078f * span);
                    if (step < .01f * mm)
                        break;
                    auto a0 = interpolate(pivot, next, step / span);
                    auto a1 = interpolate(pivot, next, (step * 2.f) / span);
                    const auto e = a0.sample.position = q + first * step;
                    const auto x = a1.sample.position = e + second * step;
                    // Both new controls are distal to the fixed station.
                    // The gather index and pinned path are unchanged.
                    if (turn_cos(p, q, e) < rounded_cos || turn_cos(q, e, x) < rounded_cos ||
                        turn_cos(e, x, r) < rounded_cos ||
                        (j + 2 < path.size() && turn_cos(x, r, position(j + 2)) <
                            std::min(rounded_cos, turn_cos(q, r, position(j + 2)) - .005f)) ||
                        !supports_fillet(pivot, a0, j + 1) || !supports_fillet(a0, a1, j + 1) ||
                        !supports_fillet(a1, next, j + 1))
                        continue;
                    path.insert(path.begin() + j + 1, {a0, a1});
                    if (j < fiber.surface_rail_start)
                        fiber.surface_rail_start += 2;
                    rounded = changed = true;
                    j += 2;
                    break;
                }
                if (rounded)
                    continue;
            }
            const bool divide_three = !anchored && turn < .128f;
            const std::size_t extra = anchored || divide_three ? 2 : 1;
            const auto h0 = length(q - p), h1 = length(r - q);
            const auto incoming = unit(q - p), outgoing = unit(r - q);
            for (float reach : {3.5f, 1.5f, .6f, .22f, .08f, .03f}) {
                const float trim = std::min({.32f * h0, .32f * h1, reach * mm});
                if (trim < .009f * mm)
                    break;
                auto entry = interpolate(pivot, prev, trim / h0);
                auto exit = interpolate(pivot, next, trim / h1);
                auto middle = pivot;
                if (anchored) {
                    // Retain the anchor and distribute its heading change
                    // across the incoming, middle and outgoing joints.
                    const float angle = std::acos(std::clamp(turn, -1.f, 1.f)) / 3.f;
                    const float weight = std::sin(angle) / (std::sin(angle) + std::sin(2.f * angle));
                    const bool initial = j == 1 && protect_launch;
                    if (!initial)
                        entry.sample.position = q - unit(mix(incoming, outgoing, weight)) * trim;
                    const auto heading = initial ? unit(incoming + outgoing) : unit(mix(outgoing, incoming, weight));
                    exit.sample.position = q + heading * trim;
                } else if (divide_three) {
                    const float angle = std::acos(std::clamp(turn, -1.f, 1.f)) / 3.f;
                    const float weight = std::sin(angle) / (std::sin(angle) + std::sin(2.f * angle));
                    middle.sample.position = q + (outgoing - incoming) * (trim * weight);
                }
                const auto valid_fillet = [&](bool moved) {
                    const auto e = entry.sample.position, m = middle.sample.position, x = exit.sample.position;
                    const float minimum = extra == 2 ?
                        std::min({turn_cos(p, e, m), turn_cos(e, m, x), turn_cos(m, x, r)}) :
                        std::min(turn_cos(p, e, x), turn_cos(e, x, r));
                    if (minimum < rounded_cos || (j > 1 && turn_cos(position(j - 2), p, e) < .025f) ||
                        (j + 2 < path.size() && turn_cos(x, r, position(j + 2)) < .025f))
                        return false;
                    if ((anchored || moved) && (!supports(prev, entry, j) || !supports(exit, next, j + 1)))
                        return false;
                    return extra == 2 ? supports_fillet(entry, middle, j) && supports_fillet(middle, exit, j + 1) :
                        supports_fillet(entry, exit, j < fiber.surface_rail_start ? j : j + 1);
                };
                bool accepted = valid_fillet(false);
                if (!accepted && !anchored && !profile.stem) {
                    // On a blade, an otherwise smooth bevel can leave the
                    // measured sheet. Seat the whole fillet on its own wall.
                    const auto point = mix(entry.sample.position, exit.sample.position, .5f);
                    const auto face = pivot.sample.support.face;
                    const auto component = face >= 0 ? a.faces[face].component : invalid_id;
                    if (const auto wall = nearest_exterior(a, point, 7.f * mm, {pivot.sample.outward, .35f, component});
                        wall && wall->distance > 1.5f * mm) {
                        const auto shift = unit(wall->position - point) * std::min(3.f * mm, wall->distance - 1.5f * mm);
                        entry.sample.position = entry.sample.position + shift;
                        middle.sample.position = middle.sample.position + shift;
                        exit.sample.position = exit.sample.position + shift;
                        accepted = valid_fillet(true);
                    }
                }
                if (!accepted)
                    continue;
                const auto prefix_extra = j == fiber.gather ? 1 : j < fiber.gather ? extra : 0;
                if (fiber.gather + prefix_extra > max_gather_index || path.size() + extra > max_fiber_controls) {
                    const auto original_index = j;
                    std::optional<RootedFiber> saved;
                    bool room = true;
                    while (fiber.gather + prefix_extra > max_gather_index || path.size() + extra > max_fiber_controls) {
                        const bool proximal = fiber.gather + prefix_extra > max_gather_index;
                        const auto k = borrow(proximal ? 1 : fiber.gather + 1,
                                              proximal ? fiber.gather : path.size() - 1, j, rounded_cos);
                        if (k == path.size()) {
                            room = false;
                            break;
                        }
                        if (!saved && (path.size() + extra > max_fiber_controls + 1 ||
                                       fiber.gather + prefix_extra > max_gather_index + 1))
                            saved = fiber;
                        remove(k);
                        if (k < j)
                            --j;
                    }
                    if (!room) {
                        if (saved)
                            fiber = std::move(*saved);
                        j = original_index;
                        continue;
                    }
                }
                path[j] = entry;
                if (extra == 2)
                    path.insert(path.begin() + j + 1, {middle, exit});
                else
                    path.insert(path.begin() + j + 1, exit);
                const auto shift = [&](std::uint32_t &station) {
                    if (j < station)
                        station += std::uint32_t(extra);
                    else if (j == station)
                        ++station;
                };
                shift(fiber.gather);
                shift(fiber.surface_rail_start);
                j += extra;
                changed = true;
                break;
            }
        }
        if (!changed)
            break;
    }
    // A joint can remain sharp when neither neighbor can move alone. Rotate
    // both short handles together and test the resulting local path.
    for (int pass = 0; pass < 2; ++pass) {
        bool changed = false;
        for (std::size_t j = 2; j + 2 < path.size(); ++j) {
            const auto pivot = position(j), left = position(j - 1), right = position(j + 1);
            const float bend = turn_cos(left, pivot, right);
            if (bend >= rounded_cos)
                continue;
            const bool move_left = !fixed(j - 1), move_right = !fixed(j + 1);
            if (!move_left && !move_right)
                continue;
            auto p0 = path[j - 1], p1 = path[j + 1];
            const float l0 = length(pivot - left), l1 = length(right - pivot);
            const auto incoming = unit(pivot - left), outgoing = unit(right - pivot);
            const auto axis = unit(incoming + outgoing);
            const auto step0 = pivot - axis * l0 - left, step1 = pivot + axis * l1 - right;
            const auto cap_move = [&](Vec3f d) { return d * std::min(1.f, 3.f * mm / std::max(1e-12f, length(d))); };
            const auto first = move_left ? cap_move(step0) : Vec3f{};
            const auto last = move_right ? cap_move(step1) : Vec3f{};
            const auto outer_left = position(j - 2), outer_right = position(j + 2);
            const auto previous_turn = turn_cos(outer_left, left, pivot);
            const auto next_turn = turn_cos(pivot, right, outer_right);
            for (const float t : {1.f, .72f, .48f, .27f}) {
                p0.sample.position = left + first * t;
                p1.sample.position = right + last * t;
                const auto a0 = p0.sample.position, a1 = p1.sample.position;
                if (turn_cos(a0, pivot, a1) < rounded_cos ||
                    turn_cos(outer_left, a0, pivot) < std::min(rounded_cos, previous_turn) ||
                    turn_cos(pivot, a1, outer_right) < std::min(rounded_cos, next_turn) ||
                    (j > 2 && turn_cos(position(j - 3), outer_left, a0) <
                        std::min(rounded_cos, turn_cos(position(j - 3), outer_left, left))) ||
                    (j + 3 < path.size() && turn_cos(a1, outer_right, position(j + 3)) <
                        std::min(rounded_cos, turn_cos(right, outer_right, position(j + 3)))))
                    continue;
                if (move_left && (!supports(path[j - 2], p0, j - 1) || !supports(p0, path[j], j)))
                    continue;
                if (move_right && (!supports(path[j], p1, j + 1) || !supports(p1, path[j + 2], j + 2)))
                    continue;
                path[j - 1] = p0;
                path[j + 1] = p1;
                changed = true;
                break;
            }
        }
        if (!changed)
            break;
    }
    finish_compacted_fiber(a, profile, fiber);
}

bool geodesic_detail::offset_rooted_master(const SourceAnalysis &a, const RootedFiber &master, const DraftCurve &curve,
                          const FiberProfile &profile, float radius, float depth, RootedFiber &fiber) {
    if (profile.scalp_fill)
        return false;
    fiber = master;
    auto &points = fiber.points;
    const auto original = std::span(master.points);
    const float mm = a.frame.canonical_mm(1.f);
    const float lateral = (curve.flyaway_key - .5f) * 1.8f * mm;
    auto supported = [&](std::size_t i, Vec3f from, Vec3f to) {
        auto p = original[i - 1].sample, q = original[i].sample;
        p.position = from;
        q.position = to;
        return fiber_edit_span(a, p, q, i <= master.surface_rail_start, i <= master.gather);
    };
    bool diverged = false;
    for (std::size_t i = 1; i + 1 < points.size(); ++i) {
        if (i <= std::max(1u, master.authored_shell_entry) || i == master.gather)
            continue;
        const auto p = original[i].sample.position;
        const auto prev = points[i - 1].sample.position, next = original[i + 1].sample.position;
        const auto across = unit(cross(original[i].sample.outward, next - original[i - 1].sample.position));
        const auto q = p + across * (lateral * smooth(original[i].stream_u / .12f));
        if (length(q - p) > .025f * mm && supported(i, prev, q) && supported(i + 1, q, next) &&
            turn_cos(prev, q, next) >= .84f &&
            (i < 2 || turn_cos(points[i - 2].sample.position, prev, q) >= .84f) &&
            (i + 2 == points.size() || turn_cos(q, next, original[i + 2].sample.position) >= .84f)) {
            points[i].sample.position = q;
            diverged = true;
        }
    }
    // Only borrow geometry. Neither the bound shoulder nor the follicle is
    // a shaft gauge. The caller resamples the full profile after stem repair.
    for (auto &p : points) {
        p.radius = radius;
        p.volume_depth = depth;
    }
    return diverged && !near_return(points, profile.return_clearance, fold_zone(a, fiber.gather));
}

void geodesic_detail::bind_fiber(const SourceAnalysis &a, const SolveOptions &o, const DraftCurve &curve,
                RootedFiber &fiber, float gather_u) {
    auto &points = fiber.points;
    float arc = 0.f;
    for (std::size_t j = 1; j < points.size(); ++j) {
        arc += length(points[j].sample.position - points[j - 1].sample.position);
        points[j].stream_u = arc;
    }
    const float gather_length = points[fiber.gather].stream_u;
    const float mm = a.frame.canonical_mm(1);
    const float base = points[fiber.gather].radius;
    const float follicle = std::min(.25f * base, .16f * mm);
    const float gather_radius = std::min(.72f * base, .25f * mm);
    for (std::size_t j = 0; j < points.size(); ++j) {
        auto &p = points[j];
        const float distance = p.stream_u;
        if (j <= fiber.gather) {
            p.stream_u = gather_u * (distance / gather_length);
            const float shoulder = smooth(distance / (6.f * mm));
            p.radius = std::lerp(follicle, gather_radius, shoulder);
        } else {
            p.stream_u = std::lerp(gather_u, 1.f, (distance - gather_length) / (arc - gather_length));
            const float join_fade = smooth((distance - gather_length) / (4.5f * mm));
            p.radius *= std::lerp(gather_radius / base, 1.f, join_fade);
        }
        if (j >= fiber.gather && curve.feather_tip) {
            const float tail = smooth((arc - distance) / (11.f * mm));
            p.radius = std::lerp(std::min(p.radius, .60f * o.tip_radius_mm * mm), p.radius, tail);
        }
    }
    points.front().stream_u = 0.f;
    points.back().stream_u = 1.f;
    // Narrow parts of a taper can round to the same float32 station.
    for (std::size_t j = points.size() - 2; j > 0; --j)
        if (points[j].stream_u >= points[j + 1].stream_u)
            points[j].stream_u = std::nextafter(points[j + 1].stream_u, 0.f);
}

float geodesic_detail::gather_fraction(const RootedFiber &fiber) {
    float prefix = 0.f, whole = 0.f;
    for (std::size_t j = 1; j < fiber.points.size(); ++j) {
        whole += length(fiber.points[j].sample.position - fiber.points[j - 1].sample.position);
        if (j == fiber.gather)
            prefix = whole;
    }
    return prefix / whole;
}

namespace {

bool fits_control_budget(const RootedFiber &fiber) {
    return fiber.points.size() >= 4 && fiber.points.size() <= max_fiber_controls &&
        fiber.gather >= 2 && fiber.gather <= max_gather_index && fiber.gather + 1 < fiber.points.size();
}

} // namespace

bool geodesic_detail::has_sharp_joint(std::span<const DraftPoint> path) {
    for (std::size_t j = 1; j + 1 < path.size(); ++j)
        if (turn_cos(path[j - 1].sample.position, path[j].sample.position, path[j + 1].sample.position) < .746f)
            return true;
    return false;
}

bool geodesic_detail::rebuild_stem_offsets(const SourceAnalysis &a, const RootedFiber &master, const FiberProfile &profile,
                          RootedFiber &fiber, Vec3f measured_axis) {
    if (!fits_control_budget(master) || has_sharp_joint(master.points))
        return false;
    auto candidate = master;
    auto &path = candidate.points;
    const auto &measured = fiber.points;
    const auto gather = std::size_t(master.gather), source_gather = std::size_t(fiber.gather);
    const float mm = a.frame.scene_mm(1.f);
    std::vector<Vec3f> axes(path.size()), tangents(path.size()), section(path.size());
    std::vector<float> arc(path.size());
    for (std::size_t j = 0; j < path.size(); ++j) {
        const auto p = path[j].sample.position;
        const auto incoming = j ? unit(p - path[j - 1].sample.position) : Vec3f{};
        const auto outgoing = j + 1 < path.size() ? unit(path[j + 1].sample.position - p) : Vec3f{};
        const auto t = tangents[j] = unit(incoming + outgoing);
        auto seed = unit(tangent(measured_axis, t));
        if (length(seed) < .5f)
            seed = unit(cross(path[j].sample.outward, t));
        if (length(seed) < .5f)
            seed = unit(cross(std::abs(t.z) > .7f ? Vec3f{1, 0, 0} : Vec3f{0, 0, 1}, t));
        axes[j] = j ? transport_section(axes[j - 1], tangents[j - 1], t) : seed;
        if (j && dot(axes[j], axes[j - 1]) < 0.f)
            axes[j] = axes[j] * -1.f;
        if (j)
            arc[j] = arc[j - 1] + length(p - path[j - 1].sample.position);
    }
    float previous = 0.f;
    for (std::size_t j = 0; j < path.size(); ++j) {
        const auto p = path[j].sample.position, t = tangents[j];
        const auto end = j <= gather ? source_gather : measured.size() - 1;
        const auto begin = std::min(end - 1, std::size_t(previous));
        const bool anchor = !j || j == gather || j + 1 == path.size();
        DraftPoint sample = measured[!j ? 0 : end];
        if (!anchor) {
            float best = std::numeric_limits<float>::infinity();
            float coordinate = previous;
            for (std::size_t k = begin; k < end; ++k) {
                const auto from = measured[k].sample.position;
                const auto delta = measured[k + 1].sample.position - from;
                const float projected = dot(delta, t);
                if (projected <= .24f * length(delta))
                    continue;
                const auto u = std::clamp(dot(p - from, t) / projected,
                    std::clamp(previous - float(k), 0.f, 1.f), 1.f);
                const auto offset = from + delta * u - p;
                const float axial = dot(offset, t);
                const float score = dot(offset, offset) + 5.f * axial * axial;
                if (score < best) {
                    best = score;
                    coordinate = float(k) + u;
                    sample = interpolate(measured[k], measured[k + 1], u);
                }
            }
            if (!std::isfinite(best))
                return false;
            previous = coordinate;
        } else {
            previous = j ? float(end) : 0.f;
        }
        const auto basis = axes[j], depth = cross(t, basis);
        const auto offset = sample.sample.position - p;
        section[j] = {dot(offset, basis), dot(offset, depth), dot(offset, t)};
        path[j].sample.support = sample.sample.support;
        path[j].sample.outward = sample.sample.outward;
        path[j].radius = sample.radius;
        path[j].volume_depth = sample.volume_depth;
    }
    const auto matched = path;
    const auto exact = section;
    for (const float factor : {.28f, .48f, .68f}) {
        section = exact;
        for (int pass = 0; pass < 4; ++pass) {
            auto previous = section.front();
            for (std::size_t j = 1; j + 1 < section.size(); ++j) {
                const auto current = section[j];
                const float t = (arc[j] - arc[j - 1]) / (arc[j + 1] - arc[j - 1]);
                if (j != gather)
                    section[j] = mix(current, mix(previous, section[j + 1], t), factor);
                previous = current;
            }
        }
        path = matched;
        for (std::size_t j = 0; j < path.size(); ++j) {
            auto shift = section[j] - exact[j];
            // Bound the repair in the measured cross-section. The endpoints
            // and emergence still have the original offsets and pin.
            shift = shift * std::min(1.f, (2.8f * mm) / std::max(length(shift), 1e-12f));
            const auto offset = exact[j] + shift;
            path[j].sample.position = path[j].sample.position + axes[j] * offset.x +
                cross(tangents[j], axes[j]) * offset.y + tangents[j] * offset.z;
        }
        path.front() = measured.front();
        path[gather] = measured[source_gather];
        path.back() = measured.back();
        if (has_sharp_joint(path)) {
            refit_corner_windows(a, candidate, profile);
            fair_fixed_handoff(a, candidate, profile);
        }
        if (has_sharp_joint(path))
            continue;
        bool supported = true;
        for (std::size_t j = 1; supported && j < path.size(); ++j)
            supported = fiber_edit_span(a, path[j - 1].sample, path[j].sample, j <= candidate.surface_rail_start, j <= gather);
        if (supported) {
            fiber = std::move(candidate);
            return true;
        }
    }
    return false;
}

// A detached hanging lock or overlapping plait lobe can have a valid stroke
// without a usable follicle. Continue a nearby rooted rail on the same layer.
void geodesic_detail::graft_distal_streams(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o,
                          const GroomDraft &d, const ExteriorLaneLimits &limits,
                          std::span<const std::vector<std::size_t>> lanes, std::span<MasterStream> streams) {
    const auto head = a.cranial.head_center;
    const float mm = a.frame.canonical_mm(1.f), r = a.cranial.skull_radius;
    const float pitch = 15.f * mm;
    struct Site {
        std::size_t stream;
        unsigned station;
        int bundle;
        Vec3f position, heading, outward;
    };
    // Propagate successful fits through successive supported plait contacts.
    // Only newly rooted donors can improve an unresolved lane on the next pass.
    std::vector<unsigned char> frontier(streams.size());
    for (std::size_t sweep = 0; sweep < 2 || (d.tracked_plaits && sweep < streams.size()); ++sweep) {
        std::unordered_map<Cell, std::vector<Site>, CellHash> field;
        for (std::size_t i = 0; i < streams.size(); ++i) {
            const auto &donor = streams[i];
            if ((sweep >= 2 && (!frontier[i] || donor.curve.braid_bundle < 0)) ||
                donor.curve.pin.triangle < 0 || donor.curve.stem_routed ||
                donor.curve.updo_region == MTG_UPDO_COIL)
                continue;
            const auto &points = donor.fiber.points;
            for (unsigned j = donor.fiber.gather + 1; j < points.size(); ++j) {
                const auto p = points[j].sample.position;
                if (p.z > head.z + .23f * r && !f.relief_lobe(donor.curve.source_component))
                    continue;
                const auto dir = unit(p - points[j - 1].sample.position);
                // The lateral plait bands miss the center of the back. Add
                // descending posterior rails, not midline bangs or crossflow.
                const bool posterior = a.scalp.is_explicit && p.x < head.x - .35f * r && dir.z < -.35f;
                const bool tracked = d.tracked_plaits && donor.curve.braid_bundle >= 0;
                if (!posterior && !tracked && std::abs(p.y - head.y) < .47f * r)
                    continue;
                field[cell_at(p, 1.f / pitch)].push_back({i, j, donor.curve.braid_bundle, p, dir, points[j].sample.outward});
            }
        }
        if (field.empty())
            return;
        std::fill(frontier.begin(), frontier.end(), std::uint8_t{0});
        // The lookup owns its immutable stations and refers only to streams
        // that were already valid at the beginning of this sweep.
        parallel_ranges(streams.size(), o.thread_count, 12, [&](std::size_t first, std::size_t last) {
            std::vector<DraftPoint> exterior;
            for (auto i = first; i < last; ++i) {
                auto &stream = streams[i];
                if (stream.curve.pin.triangle >= 0)
                    continue;
                unsigned attempted = 0;
                for (const auto row : lanes[i]) {
                    if (attempted >= 4)
                        break;
                    const auto &curve = d.curves[row];
                    if ((sweep >= 2 && curve.braid_bundle < 0) || curve.stem_routed ||
                        curve.updo_region == MTG_UPDO_COIL || curve.pin.triangle >= 0)
                        continue;
                    const auto input = std::span(d.points).subspan(curve.points.first, curve.points.count);
                    const bool plait = d.tracked_plaits && curve.braid_bundle >= 0;
                    if (input.size() < 5 || (!plait && !a.scalp.is_explicit &&
                        input.back().sample.position.z > head.z - .93f * r))
                        continue;
                    ++attempted;
                    const auto profile = fiber_profile(a, f, curve, input);
                    if (!repair_stream(a, input, curve, limits, profile, exterior))
                        continue;
                    // A rejected explicit launch can be just below the ear.
                    // Judge its distal arm after repair has trimmed/reversed it.
                    if (a.scalp.is_explicit && exterior.back().sample.position.z > head.z - .65f * r)
                        continue;
                    struct Choice { const Site *site{}; unsigned local{}; float cost = INFINITY; };
                    std::array<Choice, 6> choices{};
                    const bool relief = d.tracked_plaits && f.relief_lobe(curve.source_component);
                    // Adjacent stations often share the same neighborhood. Keep
                    // the original z/y/x and donor order for equal-cost choices.
                    Cell previous{};
                    std::array<const std::vector<Site> *, 27> neighbors;
                    unsigned neighbor_count = 0;
                    for (unsigned j = 0; j + 3 < exterior.size() && j < 9; ++j) {
                        const auto &seat = exterior[j].sample;
                        const auto p = seat.position;
                        const auto cell = cell_at(p, 1.f / pitch);
                        const auto advance = unit(exterior[j + 1].sample.position - p);
                        if (j == 0 || !(cell == previous)) {
                            previous = cell;
                            neighbor_count = 0;
                            for (int dz = -1; dz <= 1; ++dz)
                                for (int dy = -1; dy <= 1; ++dy)
                                    for (int dx = -1; dx <= 1; ++dx) {
                                        const auto near = field.find({cell.x + dx, cell.y + dy, cell.z + dz});
                                        if (near != field.end())
                                            neighbors[neighbor_count++] = &near->second;
                                    }
                        }
                        for (unsigned bucket = 0; bucket < neighbor_count; ++bucket) {
                            for (const auto &site : *neighbors[bucket]) {
                                if (d.tracked_plaits && site.bundle != curve.braid_bundle && (site.bundle >= 0 || relief))
                                    continue;
                                const float align = dot(advance, site.heading);
                                if (align < .59f)
                                    continue;
                                const auto delta = p - site.position;
                                const float gap = length(delta);
                                if (gap < 1.1f * mm || gap > 14.f * mm ||
                                    dot(site.heading, delta) < .45f * gap || dot(advance, delta) < .43f * gap ||
                                    dot(site.outward, seat.outward) < .12f)
                                    continue;
                                const float cost = gap + (1.f - align) * 9.f * mm + float(j) * .65f * mm;
                                if (cost < choices.back().cost) {
                                    const auto at = std::upper_bound(choices.begin(), choices.end(), cost,
                                        [](float value, const Choice &entry) { return value < entry.cost; });
                                    std::move_backward(at, choices.end() - 1, choices.end());
                                    *at = {&site, j, cost};
                                }
                            }
                        }
                    }
                    for (const auto &choice : choices) {
                        if (!choice.site)
                            break;
                        const auto &site = *choice.site;
                        const auto &donor = streams[site.stream];
                        const auto &seat = exterior[choice.local].sample;
                        const auto &launch = donor.fiber.points[site.station].sample;
                        // A tangent match at contact does not license a return
                        // to an earlier station of the same descending trunk.
                        if (plait && !relief) {
                            const auto tip = exterior.back().sample.position;
                            const auto up = unit(a.cranial.crown_center - head);
                            if (dot(tip - launch.position, up) > .16f * r &&
                                length(tip - head) + .12f * r < length(launch.position - head))
                                continue;
                        }
                        if (!fiber_edit_span(a, launch, seat, false, false) &&
                            (crosses_cavity(a, launch.position, seat.position) ||
                             !source_span_supported(a, launch.position, seat.position, 3.1f * mm)))
                            continue;
                        auto &fiber = stream.fiber;
                        fiber.gather = donor.fiber.gather;
                        fiber.surface_rail_start = donor.fiber.surface_rail_start;
                        fiber.authored_shell_entry = donor.fiber.authored_shell_entry;
                        fiber.points.reserve(site.station + 1 + exterior.size() - choice.local);
                        fiber.points.assign(donor.fiber.points.begin(), donor.fiber.points.begin() + site.station + 1);
                        fiber.points.insert(fiber.points.end(), exterior.begin() + choice.local, exterior.end());
                        compact_fiber(a, o, profile, fiber);
                        if (fiber.points.size() < fiber.gather + 2 ||
                            has_sharp_joint(std::span(fiber.points).first(fiber.gather + 2)) ||
                            length(fiber.points.back().sample.position - exterior.back().sample.position) > 6.f * mm)
                            continue;
                        stream.curve = curve;
                        stream.curve.kind = CurveKind::macro_guide;
                        stream.curve.pin = donor.curve.pin;
                        stream.curve.scalp_gather_end = fiber.gather;
                        stream.curve.authored_shell_entry = fiber.authored_shell_entry;
                        stream.exterior = std::move(exterior);
                        frontier[i] = 1;
                        // Sweeps consume geometry only. fit_root_masters
                        // restores the recipient profile before binding once.
                        stream.grafted = true;
                        break;
                    }
                    if (stream.grafted)
                        break;
                }
            }
        });
        if (std::none_of(frontier.begin(), frontier.end(), [](auto rooted) { return rooted != 0; }))
            break; // No new donor can change the next sweep.
    }
}

bool distal_tube_contains(const SourceAnalysis &a, Vec3f p, const SurfaceHit &wall, float reach) {
    return enclosed_fiber_probe(a, p, wall, reach, a.faces[wall.ref.face].component);
}

// The selected chart, not the optional collision head, must span the skull
// and continue below it. A local patch is not evidence of a neck. Work at
// the barycentric seat so a coarse triangle can straddle the hairline.
bool cranial_follicle(const SourceAnalysis &a, Vec3f root) {
    const auto h = a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    const auto &box = a.scalp.bvh.nodes.front().bounds;
    if (root.z >= h.z - .88f * r || box.min.z >= h.z - 1.05f * r || box.max.z < h.z + .25f * r ||
        box.min.y > h.y - .5f * r || box.max.y < h.y + .5f * r)
        return true;

    // A tucked-in throat loses eligibility sooner than the broad sides of
    // the skull. Only the projecting occiput gets the lower nape allowance
    // (canonical +X is forward, independent of the selected front axis).
    const float back = (h.x - root.x) / r, side = (root.y - h.y) / r;
    const float flare = std::clamp((std::hypot(back, side) - .55f) / .25f, 0.f, 1.f);
    const float nape = std::clamp((back - .55f) / .25f, 0.f, 1.f);
    if (h.z - root.z > r * (.88f + .17f * flare + .20f * nape))
        return false;

    // A broad or offset neck may project as far back as the nape, but
    // continues straight down where the underside of the skull recedes.
    return !near_scalp(a.scalp, {root.x, root.y, root.z - .32f * r}, .04f * r);
}

// The scalp alone cannot support a visible traverse at the hairline. A
// distant roof along the skin normal is valid on the crown, but below it
// require local shell coverage, including between sparse launch controls.
bool supported_front_launch(const SourceAnalysis &a, Vec3f from, Vec3f to) {
    const auto h = a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    const float front = h.x + .20f * r, crown = h.z + .45f * r;
    if (std::max(from.x, to.x) <= front || std::min(from.z, to.z) >= crown)
        return true;
    const auto reach = std::min(.04f * r, a.frame.scene_mm(4.2f));
    const auto count = std::max(1u, unsigned(std::ceil(length(to - from) / reach)));
    for (unsigned i = 0; i < count; ++i) {
        const auto p = mix(from, to, (i + .5f) / count);
        if (p.x > front && p.z < crown && !has_exterior_within(a, p, reach))
            return false;
    }
    return true;
}

// Clearance alone cannot certify a buried launch. Follow the actual prefix
// rather than cutting a chord across the skull. An outward run must stay
// near the bed, near the source, or inside a measured, closed lock.
bool supported_lower_launch(const SourceAnalysis &a, std::span<const DraftPoint> prefix) {
    const float r = a.cranial.skull_radius;
    if (a.scalp.is_explicit)
        for (std::size_t i = 1; i < prefix.size(); ++i)
            if (!supported_front_launch(a, prefix[i - 1].sample.position, prefix[i].sample.position))
                return false;
    const float lower = a.cranial.head_center.z - .62f * r;
    const float gap = std::min(.16f * r, a.frame.canonical_mm(12.f));
    // A close nape launch cannot span the gap. Accumulate XY travel so
    // subdividing a bridge or bending it back does not defeat the check.
    float travel = 0.f;
    for (std::size_t i = 1; i < prefix.size() && travel <= gap; ++i) {
        const auto p = prefix[i - 1].sample.position, q = prefix[i].sample.position;
        if (std::min(p.z, q.z) <= lower)
            travel += std::hypot(q.x - p.x, q.y - p.y);
    }
    if (travel <= gap)
        return true;
    const auto stem = prefix.back().sample.position - prefix.front().sample.position;
    const bool across = std::hypot(stem.x, stem.y) > std::abs(stem.z);
    for (std::size_t i = 1; i < prefix.size(); ++i) {
        const auto p = prefix[i - 1].sample.position, q = prefix[i].sample.position;
        if (std::min(p.z, q.z) > lower)
            continue;
        const auto delta = q - p;
        if (!across && std::hypot(delta.x, delta.y) <= std::abs(delta.z))
            continue;
        // Two surface tolerances plus one sample pitch cover at most `gap`.
        const int steps = std::max(1, int(std::ceil(length(delta) / (.20f * gap))));
        for (int j = 0; j < steps; ++j) {
            const auto x = mix(p, q, (j + .5f) / steps);
            if (x.z > lower || near_scalp(a.scalp, x, .40f * gap) || has_exterior_within(a, x, .40f * gap))
                continue;
            const float reach = .32f * r;
            const auto wall = nearest_exterior(a, x, reach);
            if (!wall || !distal_tube_contains(a, x, *wall, reach))
                return false;
        }
    }
    return true;
}

} // namespace mtg
