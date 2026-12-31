// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "precision_internal.hpp"

// Internal head-hair handoff between reduction, final grouping and emission.
namespace mtg::motion_detail {
struct MacroReduction {
    const char *status;
    const char *reason;
    unsigned before, after;
};
enum class DriverMatch : unsigned char { exact, component_fallback, incompatible };

// Domain boundaries are mandatory. A component mismatch can drive motion
// only when no exact match exists. Only exact bindings can attract fibers.
inline DriverMatch driver_match(const DraftCurve &curve, const DraftCurve &guide, bool same_domain) {
    if (!same_domain || guide.points.count < 2)
        return DriverMatch::incompatible;
    return curve.source_component == guide.source_component ? DriverMatch::exact : DriverMatch::component_fallback;
}

[[nodiscard]] MacroReduction reduce_macro_guides(const SourceAnalysis &, const FlowAndFeatures &,
                                                const SolveOptions &, GroomDraft &, std::vector<int> *basins = nullptr);
[[nodiscard]] std::vector<DriverMatch> classify_drivers(const SourceAnalysis &, const GroomDraft &, std::span<const int>);
void enforce_motion_lock_budget(const SourceAnalysis &, GroomDraft &, unsigned limit);
} // namespace mtg::motion_detail

namespace mtg::tail_detail {
using namespace precision_detail;
using Path = std::vector<DraftPoint>;
constexpr float pi = std::numbers::pi_v<float>;

// A collar is a sink, whereas the ordinary lock graph measures distance
// *from* follicles. Keep these two boundary value problems disjoint. Sample
// the welded cranial sheet in geodesic polar order about each sink. A ray
// supplies a native triangle and barycentrics, not an ellipsoid position.
struct Basin {
    static constexpr int sectors = 320, rings = 122;
    static constexpr float step = .02f, da = 2.f * pi / sectors;
    struct Node {
        Vec3f p;
        float distance{INFINITY}, drift{};
    };
    const SourceAnalysis &a;
    const TriangleBvh &cap;
    TailTie tie;
    Vec3f head, pole, u, v;
    float r;
    bool divided;
    std::vector<Node> grid;
    std::array<int, sectors> limit{};
    std::vector<int> starts;

    Vec3f direction(float theta, float angle) const {
        return pole * std::cos(theta) + (u * std::cos(angle) + v * std::sin(angle)) * std::sin(theta);
    }
    std::optional<SurfaceHit> surface(float theta, float angle) const {
        const auto dir = direction(theta, angle);
        return ray_cast(a.mesh, cap, head + dir * (1.56f * r), dir * -1.f, .75f * r);
    }
    static int index(int i, int j) { return i * sectors + (j % sectors + sectors) % sectors; }
    const Node &at(int i, int j) const { return grid[index(i, j)]; }

    // Exact constant-speed triangle update: minimize the linear interpolant
    // of d on AB plus |P-(A+t(B-A))|, including the endpoint solutions.
    static float arrival(Vec3f p, const Node &left, const Node &right) {
        if (!std::isfinite(left.distance) || !std::isfinite(right.distance))
            return INFINITY;
        const auto edge = right.p - left.p, delta = p - left.p;
        const float width = length(edge);
        if (width < 1e-6f)
            return left.distance + length(delta);
        const float slope = std::clamp((right.distance - left.distance) / width, -.99999f, .99999f);
        const auto along = edge * (1.f / width);
        const float x = dot(delta, along), y = length(delta - along * x);
        const float s = std::clamp(x - y * slope / std::sqrt(1.f - slope * slope), 0.f, width);
        return std::lerp(left.distance, right.distance, s / width) + length(delta - along * s);
    }

    Basin(const SourceAnalysis &source, const TriangleBvh &shell, const TailTie &sink, bool split)
        : a(source), cap(shell), tie(sink), head(a.cranial.head_center), pole(unit(tie.center)),
          r(a.cranial.skull_radius), divided(split), grid(sectors * rings) {
        u = unit(cross(pole, std::abs(pole.z) < .9f ? Vec3f{0, 0, 1} : Vec3f{1, 0, 0}));
        v = cross(pole, u);
        const auto side = std::copysign(1.f, tie.center.y);
        for (int i = 1; i < rings; ++i) {
            for (int j = 0; j < sectors; ++j) {
                const auto h = surface(step * i, da * j);
                if (!h)
                    continue;
                auto &node = grid[index(i, j)];
                const auto p = node.p = (h->position - head) * (1.f / r);
                if (p.x > .80f || (p.x > .52f && p.z < .59f) || p.z < -.89f ||
                    (split && side * a.parting.distance(h->position) < 0.f))
                    continue;
                if (step * i <= tie.radius / length(tie.center) + step) {
                    node.distance = 0.f;
                } else {
                    const auto &prev = at(i - 1, j);
                    node.distance = prev.distance + length(p - prev.p);
                    for (int k : {-1, 1})
                        node.distance = std::min(node.distance, arrival(p, prev, at(i - 1, j + k)));
                }
                if (std::isfinite(node.distance))
                    limit[j] = i;
            }
        }
        for (int j = 0; j < sectors; ++j) {
            if (limit[j] >= 27)
                starts.push_back(j);
            for (int i = 2; i <= limit[j]; ++i) {
                auto &node = grid[index(i, j)];
                const auto &left = at(i, j - 1), &right = at(i, j + 1);
                if (!(node.distance > 0.f) || !std::isfinite(left.distance + right.distance))
                    continue;
                // Pull back -grad d with the inverse first fundamental form.
                // Parameterize by decreasing ring, so no two directions of
                // travel can coexist at a station or form a limit cycle.
                const auto x = node.p - at(i - 1, j).p, y = (right.p - left.p) * .5f;
                const float dx = node.distance - at(i - 1, j).distance;
                const float dy = .5f * (right.distance - left.distance);
                const float radial = dot(y, y) * dx - dot(x, y) * dy;
                if (radial > 1.e-10f)
                    node.drift = std::clamp((dot(x, x) * dy - dot(x, y) * dx) / radial, -1.f, 1.f);
            }
        }
    }

    std::optional<ScalpPin> follicle(Vec3f q) const {
        const auto &skin = a.scalp;
        if (skin.is_explicit) {
            if (auto seat = project_explicit_scalp(skin, q, .43f * r))
                return seat->pin;
            return std::nullopt;
        }
        if (a.explicit_head)
            return pin_to_scalp(skin, q, .43f * r);
        // Nearest-point projection has finite-area preimages at convex
        // vertices. A radial intersection keeps distinct seeds distinct.
        if (auto h = ray_cast(skin.mesh, skin.bvh, head, unit(q - head), 1.55f * r)) {
            auto [face, w] = h->ref;
            w = {std::max(0.f, w.x), std::max(0.f, w.y), std::max(0.f, w.z)};
            w = w * (1.f / (w.x + w.y + w.z));
            return ScalpPin{face, w, scalp_pin_uv(skin, face, w)};
        }
        return std::nullopt;
    }

    float potential(int ring, float az) const {
        const int j = int(std::floor(az));
        const float x = at(ring, j).distance, y = at(ring, j + 1).distance;
        // A one-sided stencil at the part must not interpolate infinity.
        return std::isfinite(x + y) ? std::lerp(x, y, az - j) : std::min(x, y);
    }
    float descend(int ring, float az) const {
        const int j = int(std::floor(az));
        return az - std::lerp(at(ring, j).drift, at(ring, j + 1).drift, az - j);
    }
};

// Counter-based draws also make retries on a cropped or masked dome local.
inline float sample(unsigned row, unsigned dim) {
    auto x = row * 0x9e3779b9u + dim * 0x85ebca6bu;
    x = (x ^ (x >> 16)) * 0x7feb352du;
    x = (x ^ (x >> 15)) * 0x846ca68bu;
    return float((x ^ (x >> 16)) >> 8) / 16777216.f;
}
inline Vec3f cubic(Vec3f a, Vec3f b, Vec3f c, Vec3f d, float t) {
    const auto m = mix(b, c, t);
    return mix(mix(mix(a, b, t), m, t), mix(m, mix(c, d, t), t), t);
}

// The only unsupported cap stations are the buried follicle-to-shell
// approach. The first exposed station and all its successors are ray hits.
inline bool cap_lane(const Basin &b, DraftCurve &curve, Path &path, unsigned row) {
    if (b.starts.empty())
        return false;
    const int j = b.starts[std::size_t(sample(row, 1) * float(b.starts.size()))];
    float az = float(j) + sample(row, 2) - .5f;
    const int last = b.limit[j];
    const bool boundary = sample(row, 3) < .38f;
    const int first = boundary ? last : last - int(sample(row, 4) * (last - 26));
    float offset = .95f * sample(row, 5);
    const float stop = (b.tie.radius / length(b.tie.center)) * (.80f + .22f * sample(row, 6));
    const int end = std::max(2, int(std::round(stop / Basin::step)));
    const int stride = std::max(2, (first - end + 45) / 46);
    path.clear();
    constexpr int join = 4;
    path.resize(join);
    // Sub-cell intersection with the actual parting, rather than a
    // one-cell no-man's land on each bank.
    if (b.divided && boundary) {
        const float sign = std::copysign(1.f, b.tie.center.y);
        float lo = -2.f, hi = 2.f;
        for (int n = 0; n < 6; ++n) {
            const float mid = .5f * (lo + hi);
            const auto hit = b.surface((first - mid) * Basin::step, az * Basin::da);
            if (!hit || sign * b.a.parting.distance(hit->position) < 0.f)
                lo = mid;
            else
                hi = mid;
        }
        if (lo > -2.f && hi < 2.f)
            offset = hi + .10f + offset * .30f;
    }
    int next = first;
    float previous = INFINITY, remaining = INFINITY;
    for (int i = first; i >= end; --i) {
        if (i == next) {
            const auto hit = b.surface((i - offset) * Basin::step, az * Basin::da);
            if (!hit || (b.divided && b.tie.center.y * b.a.parting.distance(hit->position) < 0.f))
                return false;
            const float potential = b.potential(i, az);
            if (!std::isfinite(potential) || (potential > 0.f && potential >= remaining))
                return false;
            remaining = potential;
            const float distance = length(hit->position - b.head - b.tie.center);
            if (distance >= previous ||
                (path.size() > join && length(hit->position - path.back().sample.position) > .14f * b.r))
                return false;
            previous = distance;
            path.push_back({{hit->position, unit(hit->position - b.head), hit->ref}});
            next = i - stride;
            if (next < end + stride / 2)
                next = end;
        }
        az = b.descend(i, az);
    }
    if (path.size() < join + 3)
        return false;
    const auto entry = path[join].sample.position;
    const auto tangent = unit(path[join + 1].sample.position - entry);
    const auto under = b.follicle(entry);
    if (!under)
        return false;
    const float depth = length(scalp_pin_position(b.a.scalp, *under) - entry);
    const float margin = std::abs(b.a.parting.distance(entry));
    const float back = std::min(.88f * depth, .90f * margin);
    const auto pin = b.follicle(entry - tangent * back);
    if (!pin)
        return false;
    const auto root = scalp_pin_position(b.a.scalp, *pin);
    const auto chord = entry - root;
    const float reach = length(chord);
    if (reach < .004f * b.r || reach > .48f * b.r)
        return false;
    constexpr float knots[]{0.f, .41f, .72f, .89f};
    for (int i = 0; i < join; ++i) {
        const auto p = cubic(root, root + chord * .52f, entry - tangent * (.24f * reach), entry, knots[i]);
        path[i].sample = {p, unit(p - b.head), {}};
    }
    curve.pin = *pin;
    curve.scalp_gather_end = join;
    curve.source_component = b.a.faces[path[join].sample.support.face].component;
    return true;
}
// The free lock needs a different chart: rotate the section normal with
// the arch. Intersect its support half-planes, not individual ribbon cores.
// This retains the silhouette while making the cross section a filled disk.
struct Arch {
    static constexpr int rows = 12, sides = 20;
    using Section = std::array<float, sides>;
    std::array<Section, rows> support{};
    Vec3f center, axis, side, up;
    float radius, bend;
    Arch(const Basin &b, std::span<const unsigned char> dome)
        : center(b.head + b.tie.center), axis(b.tie.axis), side(unit(cross({0, 0, 1}, axis))), up(cross(axis, side)),
          radius(b.tie.radius), bend(std::clamp(4.7f * radius, .38f * b.r, .62f * b.r)) {
        for (auto &section : support)
            section.fill(radius);
        for (auto i : b.a.exterior_bvh.primitives) {
            if (dome[i])
                continue;
            for (auto j : b.a.mesh.triangles[i]) {
                const auto q = b.a.mesh.vertices[j] - center;
                const float x = dot(q, axis), y = dot(q, side), z = dot(q, up) + bend;
                if (x <= 0.f || length(q) > 1.14f * b.r || std::abs(y) > .57f * b.r)
                    continue;
                const float t = std::atan2(x, z), d = std::hypot(x, z) - bend;
                const int k = int(std::round(t * 5.f));
                if (k < 1 || k >= rows || std::abs(d) > .84f * bend)
                    continue;
                for (int l = 0; l < sides; ++l) {
                    const float angle = (2.f * pi / sides) * l;
                    support[k][l] = std::max(support[k][l], y * std::cos(angle) + d * std::sin(angle));
                }
            }
        }
        for (int pass = 0; pass < 2; ++pass) {
            const auto old = support;
            for (int k = 1; k + 1 < rows; ++k)
                for (int j = 0; j < sides; ++j)
                    support[k][j] = (old[k - 1][j] + 2.f * old[k][j] + old[k + 1][j]) * .25f;
        }
    }

    Vec3f point(float t, float angle, float fill) const {
        const auto normal = up * std::cos(t) + axis * std::sin(t);
        const int k = std::min(rows - 2, int(5.f * t));
        float width = .84f * bend;
        for (int i = 0; i < sides; ++i) {
            const float cosine = std::cos(angle - i * (2.f * pi / sides));
            if (cosine > .01f)
                width = std::min(width, std::lerp(support[k][i], support[k + 1][i], 5.f * t - k) / cosine);
        }
        const float rho = fill * std::lerp(.84f * radius, 1.11f * width, ease(t / .23f));
        return center + (normal - up) * bend + (side * std::cos(angle) + normal * std::sin(angle)) * rho;
    }
};

inline bool bundle_lane(const Basin &b, const Arch &arch, DraftCurve &curve, Path &path,
                        std::span<const DraftPoint> old, unsigned row, float angle, unsigned attempt = 0) {
    const float fill = std::sqrt(sample(row, 11)) * (attempt < 8u ? 1.f : .78f);
    const float theta = attempt < 8u ? angle : angle + (sample(row, 13) - .5f) * .70f;
    const auto ring = arch.point(0.f, theta, fill);
    const auto ray = arch.side * std::cos(theta) + arch.up * std::sin(theta);
    const float run = (.13f + .09f * sample(row, 12)) * b.r;
    const auto pin = b.follicle(ring + ray * run);
    if (!pin)
        return false;
    const auto root = scalp_pin_position(b.a.scalp, *pin);
    const float span = length(root - ring);
    if (span < .03f * b.r || dot(ring - root, arch.axis) <= 0.f)
        return false;
    // Quintic Hermite approach: match position, axial velocity and the
    // transported section's centripetal acceleration at the collar. The
    // expansion envelope on the free side has zero first and second jets.
    const float speed = .72f * span;
    const auto acceleration = arch.up * (-speed * speed / (arch.bend + dot(ring - arch.center, arch.up)));
    path.clear();
    constexpr int join = 4;
    for (int i = 0; i < join; ++i) {
        const float t = float(i) / join, u = 1.f - t;
        const auto p = mix(root, ring, ease(t)) + (ring - root) * (t * u * u * u * (1.f + 3.f * t)) -
                       arch.axis * (speed * u * t * t * t * (1.f + 3.f * u)) + acceleration * (.5f * u * u * t * t * t);
        path.push_back({{p, unit(p - b.head), {}}});
    }
    const auto tip = old.back().sample.position - arch.center;
    const float exit_angle = std::atan2(dot(tip, arch.axis), arch.bend + dot(tip, arch.up));
    const bool short_lock = tip.z > -.62f * b.r && exit_angle > .36f;
    const float sweep = short_lock ? std::min(exit_angle, 2.f) : 1.89f;
    for (int i = 0; i <= 12; ++i) {
        const float t = i <= 4 ? .075f * i : .30f + (sweep - .30f) * float(i - 4) / 8.f;
        auto p = arch.point(t, theta, fill);
        if (short_lock)
            p = p + (old.back().sample.position - arch.point(sweep, theta, fill)) * ease((t / sweep - .25f) / .75f);
        path.push_back({{p, unit(p - b.head), {}}});
    }
    // Join the descending branch in its original phase. Everything past the
    // splice (including its tangent, tips and the sculpted waves) is native.
    if (!short_lock) {
        const float cut_drop = attempt < 8u ? .98f : .82f + .16f * float(attempt % 6u);
        std::size_t cut = std::min<std::size_t>(curve.scalp_gather_end + 1, old.size() - 2);
        while (cut + 2 < old.size() && old[cut].sample.position.z > arch.center.z - cut_drop * b.r)
            ++cut;
        const auto from = path.back().sample.position, to = old[cut].sample.position;
        const float gap = length(to - from);
        if (gap < .04f * b.r || gap > 2.1f * b.r)
            return false;
        const auto left = unit(from - path[path.size() - 2].sample.position);
        const auto right = unit(old[cut + 1].sample.position - to);
        const int steps = std::clamp(int(std::ceil(gap / (.11f * b.r))), 4, 16);
        for (int i = 1; i < steps; ++i) {
            const auto p = cubic(from, from + left * (.34f * gap), to - right * (.34f * gap), to, float(i) / steps);
            path.push_back({{p, unit(p - b.head), {}}});
        }
        path.insert(path.end(), old.begin() + cut, old.end());
    }
    // Suppress an abrupt change of section size at a rough silhouette.
    for (int pass = 0; pass < 5; ++pass) {
        for (unsigned i = join + 1; i + 1 < path.size() && i <= join + 28; ++i) {
            auto &p = path[i].sample.position;
            const auto x = path[i - 1].sample.position, y = path[i + 1].sample.position;
            if (dot(unit(p - x), unit(y - p)) < .83f)
                p = mix(p, (x + y) * .5f, .42f);
        }
    }
    // Remove the least informative interior samples first. Keep the ring,
    // pin and distal endpoint exact, including on a full 56-CV donor.
    while (path.size() > max_curve_controls) {
        std::size_t best = 0;
        float error = INFINITY;
        for (std::size_t i = join + 5; i + 2 < path.size(); ++i) {
            const auto x = path[i - 1].sample.position, y = path[i + 1].sample.position;
            const auto delta = path[i].sample.position - x;
            if (length(y - x) > .27f * b.r)
                continue;
            if (dot(unit(y - x), unit(x - path[i - 2].sample.position)) < .72f ||
                dot(unit(y - x), unit(path[i + 2].sample.position - y)) < .72f)
                continue;
            const float cost = length(cross(delta, unit(y - x))) + .02f * length(y - x);
            if (cost < error) {
                error = cost;
                best = i;
            }
        }
        if (!best)
            return false;
        path.erase(path.begin() + best);
    }
    curve.pin = *pin;
    curve.scalp_gather_end = join;
    return true;
}

inline bool certify(const SourceAnalysis &a, const DraftCurve &curve, Path &path,
                    const DraftCurve &original, std::span<const DraftPoint> old) {
    const float r = a.cranial.skull_radius;
    const auto join = curve.scalp_gather_end;
    if (join < 2 || join + 1 >= path.size() ||
        unsigned(curve.pin.triangle) >= a.scalp.mesh.triangles.size())
        return false;
    if (a.scalp.is_explicit && a.scalp.face_binding[curve.pin.triangle].island !=
                                   a.scalp.face_binding[original.pin.triangle].island)
        return false;
    // The collar is retraced after rooted refinement. A short splice can
    // create a new return at the free end. Retain the measured ring and
    // shorten only the suffix before transferring taper and arc stations.
    if (!a.explicit_head && !a.scalp.is_explicit)
        path.resize(inferred_free_end(a, curve, path) + 1);
    path.front().stream_u = 0.f;
    float arc = 0.f, turn = 0.f;
    Vec3f previous{};
    for (std::size_t i = 1; i < path.size(); ++i) {
        const auto d = path[i].sample.position - path[i - 1].sample.position;
        const float distance = length(d);
        if (!(distance >= 1.e-4f * r) || !std::isfinite(distance))
            return false;
        const auto tangent = d * (1.f / distance);
        if (i > 1) {
            const float cosine = dot(tangent, previous);
            if (cosine < .709f)
                return false;
            if (i <= join + 3)
                turn += std::acos(std::min(cosine, 1.f));
        }
        previous = tangent;
        arc += distance;
        path[i].stream_u = arc;
    }
    if (turn > 2.07f)
        return false;
    const auto root = scalp_pin_position(a.scalp, curve.pin);
    if (!(length(root - path.front().sample.position) <= a.frame.scene_mm(.005f)))
        return false;
    ArcStations stations;
    stations.set(old);
    std::size_t k = 0;
    for (auto &point : path) {
        point.stream_u /= arc;
        const auto source = stations.sample_at(old, point.stream_u * stations.distance.back(), k);
        point.radius = source.radius;
        point.volume_depth = source.volume_depth;
    }
    // A failed inferred master must not discard a render's certified tail
    // trace. Authored scalp and head barriers still apply to both populations.
    return guide_tube_clear(a, curve, path, curve.kind == CurveKind::macro_guide);
}

inline void trace_tail_basins(const SourceAnalysis &a, const FlowAndFeatures &flow, const SolveOptions &o,
                              GroomDraft &d, std::span<int> owner) {
    // Resolve only after the ordinary solver has separated and fitted
    // the distal locks. A sink trace owns its own seeds, pins and order;
    // no downward attachment gradient or follower edit acts on it later.
    const auto sq = [](Vec3f v) { return dot(v, v); };
    if (flow.tail_cap.empty() || d.tracked_plaits)
        return;
    const auto cap = build_sah_bvh(a.mesh, flow.tail_cap);
    std::vector<unsigned char> dome(a.faces.size()), component(a.faces.size());
    for (auto face : flow.tail_cap) {
        dome[face] = 1;
        component[a.faces[face].component] = 1;
    }
    std::vector<Basin> basins;
    std::vector<Arch> arches;
    for (const auto &tie : flow.tail_ties) {
        basins.emplace_back(a, cap, tie, flow.tail_ties.size() > 1);
        arches.emplace_back(basins.back(), dome);
    }
    const auto count = d.curves.size();
    const auto r = a.cranial.skull_radius;
    std::vector<float> angle(count);
    std::vector<std::vector<std::pair<float, unsigned>>> crossings(basins.size());
    auto original = [&](std::size_t i) {
        const auto range = d.curves[i].points;
        return std::span<const DraftPoint>(d.points).subspan(range.first, range.count);
    };
    for (unsigned i = 0; i < count; ++i) {
        const auto &c = d.curves[i];
        if (c.braid_bundle >= 0 || c.updo_region >= 0 || c.feature < 0 ||
            flow.features[c.feature].kind == FeatureKind::ahoge)
            continue;
        const auto old = original(i);
        const auto q = old[c.scalp_gather_end].sample.position - a.cranial.head_center;
        const int k =
            int(std::ranges::min_element(flow.tail_ties, {}, [&](const TailTie &tie) { return sq(q - tie.center); }) -
                flow.tail_ties.begin());
        if (c.source_component >= 0 && component[c.source_component]) {
            owner[i] = k;
            continue;
        }
        const auto &arch = arches[k];
        float closest = INFINITY, extent = 0.f;
        const auto horizontal = cross(arch.side, Vec3f{0, 0, 1});
        Vec3f entry{};
        for (std::size_t j = 1; j < old.size(); ++j) {
            const auto from = old[j - 1].sample.position - arch.center;
            const auto to = old[j].sample.position - arch.center;
            extent = std::max(extent, dot(to, horizontal));
            const auto edge = to - from;
            const auto nearest = from + edge * std::clamp(-dot(from, edge) / std::max(sq(edge), 1.e-20f), 0.f, 1.f);
            if (sq(nearest) < closest) {
                closest = sq(nearest);
                entry = nearest;
            }
        }
        if (closest < .34f * .34f * r * r && extent > .32f * r &&
            old.back().sample.position.z < arch.center.z + .16f * r) {
            owner[i] = k;
            crossings[k].emplace_back(std::atan2(dot(entry, arch.up), dot(entry, arch.side)), i);
        }
    }
    // Circular monotone transport: preserve cyclic order but remove empty
    // azimuth sectors. Choose the common rotation of least squared travel.
    std::vector<unsigned char> bundle(count);
    for (auto &rows : crossings) {
        if (rows.empty())
            continue;
        std::ranges::sort(rows);
        const float step = 2.f * pi / float(rows.size());
        double shift = 0;
        for (std::size_t j = 0; j < rows.size(); ++j)
            shift += rows[j].first - j * step;
        for (std::size_t j = 0; j < rows.size(); ++j) {
            bundle[rows[j].second] = 1;
            angle[rows[j].second] = float(shift / rows.size()) + j * step;
        }
    }
    std::vector<Path> solved(count);
    parallel_ranges(count, o.thread_count, 96, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto k = owner[i];
            if (k < 0)
                continue;
            const auto old = original(i);
            auto &path = solved[i];
            for (unsigned attempt = 0; attempt < 32u; ++attempt) {
                auto trial = d.curves[i];
                const auto seed = unsigned(i) + attempt * unsigned(count) + o.seed;
                const bool ok = bundle[i] ? bundle_lane(basins[k], arches[k], trial, path, old, seed, angle[i], attempt)
                                          : cap_lane(basins[k], trial, path, seed);
                trial.authored_shell_entry = 0;
                if (ok && certify(a, trial, path, d.curves[i], old)) {
                    // New section samples need their own material witness.
                    // The old index can now be far down the waving trunk.
                    if (bundle[i]) {
                        for (auto &p : std::span(path).subspan(trial.scalp_gather_end)) {
                            if (p.sample.support.face >= 0)
                                break;
                            if (auto hit = nearest_exterior(a, p.sample.position, .6f * r)) {
                                p.sample.support = hit->ref;
                                p.sample.outward = hit->normal;
                            }
                        }
                    }
                    d.curves[i] = trial;
                    break;
                }
                path.clear();
            }
        }
    });
    std::vector<DraftPoint> points;
    std::size_t size = 0;
    for (std::size_t i = 0; i < count; ++i)
        size += solved[i].empty() ? d.curves[i].points.count : solved[i].size();
    if (size > std::size_t(INT32_MAX))
        throw SolveError(MTG_LIMIT_EXCEEDED, "Gather exceeds signed point domain");
    points.reserve(size);
    for (std::size_t i = 0; i < count; ++i) {
        const auto path = solved[i].empty() ? original(i) : std::span<const DraftPoint>(solved[i]);
        d.curves[i].points = {unsigned(points.size()), unsigned(path.size())};
        points.insert(points.end(), path.begin(), path.end());
    }
    d.points.swap(points);
    // Include lanes that already entered a measured collar without needing a
    // retrace. Choose the closest collar deterministically when they overlap.
    for (std::size_t i = 0; i < count; ++i) {
        const auto &c = d.curves[i];
        if (owner[i] >= 0 || c.braid_bundle >= 0 || c.updo_region >= 0 ||
            (c.feature >= 0 && flow.features[c.feature].kind == FeatureKind::ahoge))
            continue;
        const auto exit = original(i)[c.scalp_gather_end].sample.position - a.cranial.head_center;
        float best = INFINITY;
        for (int k = 0; k < int(flow.tail_ties.size()); ++k) {
            const auto &tie = flow.tail_ties[k];
            const float distance = sq(exit - tie.center);
            if (distance <= tie.radius * tie.radius && distance < best) {
                best = distance;
                owner[i] = k;
            }
        }
    }
}
} // namespace mtg::tail_detail
