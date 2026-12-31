// SPDX-License-Identifier: Apache-2.0
// Sparse controls for the *finished* head groom. All fitting distances are in
// skull radii. Only the final pin, support samples and collision tests use the
// canonical mesh frame. Nothing here edits a render control or its provenance.
#include "tail_gather.hpp"

#include <map>
#include <queue>
#include <tuple>

namespace mtg {
namespace {
using namespace precision_detail;
using motion_detail::DriverMatch;
using motion_detail::MacroReduction;
using Line = std::vector<Vec3f>;
using Path = std::vector<DraftPoint>;
using Domain = std::array<int, 6>; // bank, updo, plait, foreground tier, scalp island, tail basin
constexpr int max_controls = 24;
constexpr int max_masters = 640;
constexpr int stations = 25;
constexpr int edges = stations - 1;
constexpr float radians = std::numbers::pi_v<float> / 180.f;
float sq(Vec3f v) { return dot(v, v); }

// Rotate the transverse axis with the fitted cap, not the hair's bounding box
// (which can include a very long asymmetric tail). Interpolate the same ridge
// in that frame for follicle assignment, prefix routing and cubic validation.
struct Chart {
    const SourceAnalysis &a;
    Vec3f center, side;
    float radius, mm, scene_mm;
    std::vector<int> *basins;
    const FlowAndFeatures *flow{};
    explicit Chart(const SourceAnalysis &source, std::vector<int> *owners = nullptr, const FlowAndFeatures *f = nullptr)
        : a(source), center(a.cranial.head_center), radius(a.cranial.skull_radius),
          mm(a.frame.canonical_mm(1) / radius), scene_mm(a.frame.scene_mm(1) / radius), basins(owners), flow(f) {
        Vec3d sum{};
        for (auto v : a.scalp.mesh.vertices) {
            sum.y += v.y - center.y;
            sum.z += v.z - center.z;
        }
        side = sum.z > 0 ? unit({0, float(sum.z), -float(sum.y)}) : Vec3f{0, 1, 0};
    }
    Vec3f local(Vec3f p) const { return (p - center) * (1.f / radius); }
    Vec3f canonical(Vec3f p) const { return center + p * radius; }
    float distance(Vec3f p) const {
        const auto q = canonical(p);
        const auto k = a.parting.at(q.x);
        return dot(side, q - Vec3f{k.x, k.y, k.z}) / radius;
    }
    int bank(Vec3f p) const { return a.parting.split() && distance(p) >= 0.f; }
    Domain domain(const DraftCurve &curve, Vec3f root, int basin) const {
        const auto island = a.scalp.is_explicit ? a.scalp.face_binding[curve.pin.triangle].island : 0;
        return {bank(local(root)), curve.updo_region, curve.braid_bundle, curve.foreground_tier, island, basin};
    }
    int collar_basin(const DraftCurve &curve, std::span<const DraftPoint> path) const {
        if (!flow || flow->tail_ties.empty() || curve.scalp_gather_end >= path.size())
            return -1;
        const auto exit = path[curve.scalp_gather_end].sample.position - center;
        int best_k = -1;
        float best_sq = INFINITY;
        for (int k = 0; k < int(flow->tail_ties.size()); ++k) {
            const float d2 = sq(exit - flow->tail_ties[k].center);
            if (d2 < best_sq) {
                best_sq = d2;
                best_k = k;
            }
        }
        return best_k >= 0 && best_sq <= flow->tail_ties[best_k].radius * flow->tail_ties[best_k].radius ? best_k : -1;
    }
    Vec3f normal(const ScalpPin &pin) const {
        const auto &m = a.scalp.mesh;
        const auto [i, j, k] = m.triangles[pin.triangle];
        const auto p = m.vertices[i];
        auto n = unit(cross(m.vertices[j] - p, m.vertices[k] - p));
        return !a.scalp.is_explicit && dot(n, p - center) < 0.f ? n * -1.f : n;
    }
};

float resample(std::span<const Vec3f> p, std::span<Vec3f> q) {
    float arc = 0;
    for (std::size_t j = 1; j < p.size(); ++j)
        arc += length(p[j] - p[j - 1]);
    q.front() = p.front();
    q.back() = p.back();
    std::size_t j = 1;
    float start = 0.f, width = length(p[1] - p[0]);
    for (std::size_t i = 1; i + 1 < q.size(); ++i) {
        const float s = arc * float(i) / float(q.size() - 1);
        while (j + 1 < p.size() && s > start + width) {
            start += width;
            ++j;
            width = length(p[j] - p[j - 1]);
        }
        q[i] = mix(p[j - 1], p[j], std::clamp((s - start) / std::max(width, 1e-12f), 0.f, 1.f));
    }
    return arc;
}

void evaluate(const Chart &c, std::span<const DraftPoint> path, int steps, Line &out) {
    out.clear();
    out.push_back(c.local(path[0].sample.position));
    for (unsigned i = 0; i + 3 < path.size(); ++i) {
        const auto [a, b, d, e] = guide_bezier_span(path, i);
        for (int j = 1; j <= steps; ++j) {
            const float v = float(j) / steps, u = 1.f - v;
            out.push_back(c.local((a * u + b * (3.f * v)) * (u * u) + (d * (3.f * u) + e * v) * (v * v)));
        }
    }
}

struct Track {
    std::array<Vec3f, stations> p;
    std::array<Vec3f, edges> t;
    float arc{};
    void set(std::span<const Vec3f> line) {
        resample(line, p);
        arc = 0;
        for (int i = 0; i < edges; ++i) {
            t[i] = unit(p[i + 1] - p[i]);
            arc += length(p[i + 1] - p[i]);
        }
    }
};
float shape_distance(const Track &a, const Track &b);

struct Lane {
    Track track;
    Vec3f stem{};
    int domain{}, group{};
    bool clean{}, ahoge{}, tied{};
};
struct Master {
    DraftCurve curve;
    Path path;
    Track track;
    Vec3f launch;
    std::array<Vec3f, 3> stem{};
    int domain{};
    float quality{};
    float gather_u{};
    bool forward{}, ahoge{};
};

// Solve (I + .39 D2^T D2) q = p with Dirichlet endpoints. Eliminate the
// endpoints first; the remaining Cholesky factor has just two subdiagonals.
void smooth_controls(Line &q) {
    const int end = int(q.size()) - 1;
    constexpr float w = .39f;
    std::array<float, max_controls> diag{}, sub{}, second{};
    q[1] = q[1] + q[0] * (2 * w);
    q[2] = q[2] - q[0] * w;
    q[end - 1] = q[end - 1] + q[end] * (2 * w);
    q[end - 2] = q[end - 2] - q[end] * w;
    for (int i = 1; i < end; ++i) {
        if (i > 2) {
            second[i] = w / diag[i - 2];
            q[i] = q[i] - q[i - 2] * second[i];
        }
        if (i > 1) {
            sub[i] = (-4 * w - second[i] * sub[i - 1]) / diag[i - 1];
            q[i] = q[i] - q[i - 1] * sub[i];
        }
        const float d = 1.f + (i == 1 || i == end - 1 ? 5 : 6) * w;
        diag[i] = std::sqrt(d - sub[i] * sub[i] - second[i] * second[i]);
        q[i] = q[i] * (1.f / diag[i]);
    }
    for (int i = end - 1; i > 0; --i) {
        if (i + 2 < end)
            q[i] = q[i] - q[i + 2] * second[i + 2];
        q[i] = (q[i] - q[i + 1] * sub[i + 1]) * (1.f / diag[i]);
    }
}

// Pitch is elevation from the tangent plane, measured against the actual pin
// triangle. Diffuse excess bend before projecting the remaining tangent cones.
Line fair(std::span<const Vec3f> line, Vec3f normal) {
    float arc = 0;
    for (std::size_t j = 1; j < line.size(); ++j)
        arc += length(line[j] - line[j - 1]);
    // Give short wisps 14 CVs; reserve the extra knots for long free curls.
    const int n = arc < .35f ? 13 : int(std::clamp(std::ceil(arc / .268f), 15.f, float(max_controls - 1)));
    Line target(n + 1), q(n + 1), t(n);
    resample(line, target);
    auto smoothed = target;
    smooth_controls(smoothed);
    const float step = resample(smoothed, q) / n;
    for (int i = 0; i < n; ++i)
        t[i] = unit(q[i + 1] - q[i]);
    const float vertical = dot(t[0], normal);
    const auto tangent = unit(t[0] - normal * vertical);
    const float lift = std::clamp(vertical, .265f, .761f);
    t[0] = tangent * std::sqrt(1.f - lift * lift) + normal * lift;
    for (int pass = 0; pass < 7; ++pass) {
        bool sharp = false;
        for (int i = 1; i < n; ++i)
            sharp |= dot(t[i - 1], t[i]) < .76f;
        if (!sharp)
            break;
        auto prev = t[0];
        for (int i = 1; i < n; ++i) {
            const auto cur = t[i];
            t[i] = unit(cur * .52f + (prev + t[std::min(i + 1, n - 1)]) * .24f);
            prev = cur;
        }
    }
    Vec3f sum{};
    float fit = 0, weight = 0;
    constexpr float cone = .747f; // 41.7 degrees, below the visible Finish gate.
    for (int i = 0; i < n; ++i) {
        if (i && dot(t[i - 1], t[i]) < cone) {
            const auto prev = t[i - 1];
            const auto ortho = unit(t[i] - prev * dot(prev, t[i]));
            t[i] = prev * cone + ortho * std::sqrt(1 - cone * cone);
        }
        sum = sum + t[i];
        fit += dot(sum, target[i + 1] - target.front());
        weight += sq(sum);
    }
    const float spacing = std::clamp(fit / std::max(weight, 1e-8f), .94f * step, 1.06f * step);
    for (int i = 0; i < n; ++i)
        q[i + 1] = q[i] + t[i] * spacing;
    return q;
}

float shape_quality(const Line &q, int join, Vec3f normal, bool coil) {
    const int n = int(q.size()) - 1;
    const auto launch = unit(q[1] - q[0]);
    const auto pitch = dot(normal, launch);
    if (!(pitch > .26f && pitch < .765f))
        return 0;
    float prefix = 0, turn = 0, arc = 0;
    auto prev = launch;
    for (int i = 0; i < n; ++i) {
        const auto u = unit(q[i + 1] - q[i]);
        const float cosine = dot(prev, u);
        if (!(cosine > .744f) || (i < join + 4 && dot(u, launch) < -.195f))
            return 0;
        if (i) {
            const float bend = std::acos(std::min(1.f, cosine));
            turn += bend;
            if (i <= join + 2)
                prefix += bend;
        }
        arc += length(q[i + 1] - q[i]);
        prev = u;
    }
    // An individually smooth launch can still double back cumulatively.
    // Test the control polygon, allowing intentional wraps in the coil.
    const float min_chord = turn > 269.5f * radians ? .455f : .405f;
    if (prefix > 109.5f * radians || arc < .1f ||
        (!coil && length(q.back() - q.front()) < min_chord * arc))
        return 0;
    return std::exp(-.0028f * prefix / radians);
}

bool certify_master(const Chart &c, Master &m) {
    if (c.basins && !c.a.explicit_head && !c.a.scalp.is_explicit &&
        inferred_free_end(c.a, m.curve, m.path) + 1 < m.path.size())
        return false;
    Line samples;
    evaluate(c, m.path, 18, samples);
    const auto side = c.bank(samples.front());
    if (c.a.parting.split())
        for (auto p : samples)
            if (sq(p) < 1.321f * 1.321f && c.bank(p) != side)
                return false;
    if (!guide_tube_clear(c.a, m.curve, m.path, c.basins != nullptr))
        return false;
    evaluate(c, m.path, 4, samples);
    m.track.set(samples);
    return true;
}

// Rebuild only a proposed master. Interpolate the donor's real support,
// radius and depth rather than copying a render row's point indices.
bool finish_master(const Chart &c, const DraftCurve &source, std::span<const DraftPoint> donor,
                   const ScalpPin &pin, const Line &q, float fraction, Master &m) {
    const int n = int(q.size()) - 1;
    const int join = std::clamp(int(std::lround(fraction * n)), 2, std::min(8, n - 1));
    const auto normal = c.normal(pin), launch = unit(q[1] - q[0]);
    m.quality = shape_quality(q, join, normal, source.updo_region == MTG_UPDO_COIL);
    if (!m.quality)
        return false;
    if (c.basins && source.braid_bundle >= 0 && !c.a.explicit_head && !c.a.scalp.is_explicit) {
        // A rare plait can start on the opposite bank. A radial detour may
        // clear the part but lift the entire approach above its real lobe.
        float roof = -INFINITY;
        for (const auto &point : donor)
            roof = std::max(roof, c.local(point.sample.position).z);
        if (std::ranges::any_of(q, [&](Vec3f p) { return p.z > std::max(1.f, roof) + 11.f * c.mm; }))
            return false;
    }
    m.curve = source;
    m.curve.kind = CurveKind::macro_guide;
    m.curve.pin = pin;
    m.curve.pin.uv = scalp_pin_uv(c.a.scalp, pin.triangle, pin.barycentric);
    m.curve.scalp_gather_end = unsigned(join);
    m.curve.authored_shell_entry = 0;
    m.curve.points = {0, unsigned(q.size())};
    m.gather_u = source.scalp_gather_end ? donor[source.scalp_gather_end].stream_u : 0.f;
    m.launch = unit(launch - normal * dot(launch, normal));
    m.path.resize(q.size());
    ArcStations along;
    along.set(donor);
    std::size_t j = 0;
    for (int i = 0; i <= n; ++i) {
        auto &point = m.path[i];
        point = along.sample_at(donor, along.distance.back() * (float(i) / n), j);
        point.sample.position = c.canonical(q[i]);
        if (m.forward && i < join) {
            point.sample.outward = unit(q[i]);
            point.sample.support = {};
        }
    }
    m.path.front().sample.position = scalp_pin_position(c.a.scalp, pin);
    if (c.basins && !c.a.scalp.is_explicit && !c.a.explicit_head && !guide_tube_clear(c.a, m.curve, m.path, true)) {
        const float mm_world = c.a.frame.canonical_mm(1);
        const auto base_path = m.path;
        for (float clearance_mm : {.12f, .35f, .80f, 1.6f, 2.8f}) {
            auto candidate = base_path;
            float along_mm = 0.f;
            for (int i = 1; i < n && along_mm < 36.f; ++i) {
                along_mm += length(base_path[i].sample.position - base_path[i - 1].sample.position) / mm_world;
                auto &pos = candidate[i].sample.position;
                if (const auto foot = pin_to_scalp(c.a.scalp, pos, 32.f * mm_world)) {
                    const auto foot_pos = scalp_pin_position(c.a.scalp, *foot);
                    const auto n_loc = c.normal(*foot);
                    const float h = dot(pos - foot_pos, n_loc);
                    if (length((pos - foot_pos) - n_loc * h) < 2.5f * mm_world && h < clearance_mm * mm_world)
                        pos = pos + n_loc * (clearance_mm * mm_world - h);
                }
                if (i == 1) {
                    const auto seg = pos - candidate[0].sample.position;
                    const float seg_len = length(seg);
                    if (seg_len > 1e-7f && dot(seg, normal) < .27f * seg_len)
                        pos = pos + normal * (.28f * seg_len - dot(seg, normal));
                }
            }
            Line q_lifted;
            q_lifted.reserve(candidate.size());
            for (const auto &pt : candidate)
                q_lifted.push_back(c.local(pt.sample.position));
            const float q_qual = shape_quality(q_lifted, join, normal, source.updo_region == MTG_UPDO_COIL);
            if (!q_qual)
                continue;
            m.path = std::move(candidate);
            m.quality = q_qual;
            const auto l_dir = unit(q_lifted[1] - q_lifted[0]);
            m.launch = unit(l_dir - normal * dot(l_dir, normal));
            if (certify_master(c, m))
                return true;
        }
        return false;
    }
    return certify_master(c, m);
}

Vec3f at_distance(std::span<const Vec3f> line, float s) {
    for (std::size_t j = 1; j < line.size(); ++j) {
        const float width = length(line[j] - line[j - 1]);
        if (width >= s && width > 0)
            return mix(line[j - 1], line[j], s / width);
        s -= width;
    }
    return line.back();
}

// Counter-based sampling: changing the range scheduler or thread count must
// never change a reservoir, a tie-break, or an accumulation order.
float draw(unsigned x) {
    x ^= x >> 16;
    x *= 0x7feb352du;
    x ^= x >> 15;
    x *= 0x846ca68bu;
    x ^= x >> 16;
    return float((x >> 9) + 1) / 8388609.f;
}

struct Population {
    const Chart &c;
    const GroomDraft &d;
    std::vector<Lane> lanes;
    std::vector<Domain> domains;
    std::vector<std::vector<int>> groups, render;

    std::span<const DraftPoint> path(int i) const {
        const auto range = d.curves[i].points;
        return std::span(d.points).subspan(range.first, range.count);
    }
    Population(const Chart &chart, const FlowAndFeatures &flow, const GroomDraft &draft, unsigned threads)
        : c(chart), d(draft), lanes(d.curves.size()) {
        parallel_ranges(lanes.size(), threads, 96, [&](auto first, auto last) {
            Line line;
            for (auto i = first; i < last; ++i) {
                auto &x = lanes[i].track;
                evaluate(c, path(int(i)), 4, line);
                x.set(line);
                const auto &curve = d.curves[i];
                if (c.basins) {
                    const auto start = at_distance(line, 3.f * c.mm);
                    const auto normal = c.normal(curve.pin);
                    const auto heading = [&](float mm) {
                        const auto v = at_distance(line, mm * c.mm) - start;
                        return unit(v - normal * dot(v, normal));
                    };
                    // Equalize short and long donors. A local launch alone can
                    // point across the bank that the rest of the stem follows.
                    lanes[i].stem = unit(heading(15) + heading(45) * .7f);
                }
                const float pitch = dot(x.t[0], c.normal(curve.pin));
                bool ok = x.arc > .29f && pitch > -.4f && pitch < .965f &&
                    (curve.updo_region == MTG_UPDO_COIL || length(x.p.back() - x.p[0]) > .39f * x.arc);
                for (int j = 1; j < edges && ok; ++j)
                    ok = dot(x.t[j - 1], x.t[j]) > -.174f && (j > 4 || dot(x.t[0], x.t[j]) > -.55f);
                lanes[i].clean = ok;
                if (!flow.retain_braid_graph && !flow.tail_ties.empty() && !d.tracked_plaits && x.arc > .85f) {
                    const auto exit = path(int(i))[curve.scalp_gather_end].sample.position - c.center;
                    lanes[i].tied = std::ranges::any_of(flow.tail_ties, [&](const TailTie &tie) {
                        return length(exit - tie.center) <= tie.radius;
                    });
                }
                lanes[i].ahoge = (curve.stem_routed && length(curve.plume_width_axis) > .5f) ||
                                  (curve.feature >= 0 && flow.features[curve.feature].kind == FeatureKind::ahoge);
            }
        });
        std::map<Domain, int> partition;
        std::map<std::tuple<int, LockId, ComponentId, bool>, int> cells;
        for (int i = 0; i < int(lanes.size()); ++i) {
            const auto &curve = d.curves[i];
            auto &lane = lanes[i];
            const auto key = c.domain(curve, path(i).front().sample.position, c.basins ? (*c.basins)[i] : -1);
            auto [it, fresh] = partition.try_emplace(key, int(domains.size()));
            if (fresh) {
                domains.push_back(key);
                render.emplace_back();
            }
            lane.domain = it->second;
            if (unsigned(i) >= d.guide_curve_count)
                render[lane.domain].push_back(i);
            const auto cell = std::tuple(lane.domain, curve.lock_id, curve.source_component, lane.ahoge);
            auto [g, added] = cells.try_emplace(cell, int(groups.size()));
            if (added)
                groups.emplace_back();
            lane.group = g->second;
            groups[lane.group].push_back(i);
        }
    }

    // Anchored, tangent-gated Frechet estimate. Even at a common tie, two
    // different winding phases are never averaged. A singleton is a medoid.
    bool fit(int row, Master &m) const {
        const auto &lane = lanes[row];
        const auto &x = lane.track;
        const auto &curve = d.curves[row];
        const auto donor = path(row);
        // A long tail can spend less than one uniform master interval on
        // the whole neck. Preserve its native collar and early arch as
        // separate knots, then fit the remaining length at coarser spacing.
        if (lane.tied && donor.size() > curve.scalp_gather_end + 5) {
            Line q(max_controls);
            const auto join = curve.scalp_gather_end;
            q[0] = x.p[0];
            q[1] = c.local(donor[join / 2].sample.position);
            q[2] = c.local(donor[join].sample.position);
            q[3] = c.local(donor[join + 2].sample.position);
            Line distal;
            for (std::size_t i = join + 4; i < donor.size(); ++i)
                distal.push_back(c.local(donor[i].sample.position));
            resample(distal, std::span(q).subspan(4));
            smooth_controls(q);
            q[2] = mix(q[2], c.local(donor[join].sample.position), .54f);
            for (int pass = 0; pass < 6; ++pass)
                for (int i = 1; i + 1 < max_controls; ++i)
                    if (i != 2 && dot(unit(q[i] - q[i - 1]), unit(q[i + 1] - q[i])) < .76f)
                        q[i] = mix(q[i], (q[i - 1] + q[i + 1]) * .5f, .36f);
            m.forward = true;
            if (finish_master(c, curve, donor, curve.pin, q, 2.f / (max_controls - 1), m)) {
                m.domain = lane.domain;
                m.ahoge = lane.ahoge;
                return true;
            }
            return false;
        }
        const auto &group = groups[lane.group];
        std::vector<std::pair<float, int>> near;
        for (auto j : group) {
            const auto &y = lanes[j].track;
            if (!lanes[j].clean || std::abs(x.arc - y.arc) >= .23f * x.arc)
                continue;
            const float delta = sq(x.p[0] - y.p[0]) + .4225f * sq(x.p[8] - y.p[8]) +
                                .2025f * sq(x.p.back() - y.p.back());
            near.emplace_back(delta, j);
        }
        const auto count = std::min<std::size_t>(near.size(), 24);
        std::partial_sort(near.begin(), near.begin() + count, near.end());
        std::array<Vec3f, stations> mean{};
        float total = 0;
        int support = 0;
        for (std::size_t k = 0; k < count; ++k) {
            const auto &y = lanes[near[k].second].track;
            float cosine = 0, peak = 0, distance = 0;
            for (int i = 0; i < edges; ++i) {
                const auto co = dot(x.t[i], y.t[i]);
                if (co < .72f) {
                    cosine = 0;
                    break;
                }
                cosine += co / edges;
            }
            if (cosine < .895f)
                continue;
            for (int i = 0; i < stations; ++i) {
                const float diff = length(x.p[i] - y.p[i]);
                peak = std::max(diff, peak);
                distance += diff / stations;
            }
            if (peak > .07f + .16f * x.arc)
                continue;
            const float w = std::exp(-distance / (.035f + .043f * x.arc) - 4.f * (1.f - cosine));
            for (int i = 0; i < stations; ++i)
                mean[i] = mean[i] + y.p[i] * w;
            total += w;
            ++support;
        }
        if (!support)
            return false;
        const auto offset = x.p[0] - mean[0] * (1.f / total);
        for (int i = 0; i < stations; ++i) {
            const float u = 1.f - float(i) / edges;
            mean[i] = mix(x.p[i], mean[i] * (1.f / total) + offset * (u * u * u * u), .68f);
        }
        mean[0] = x.p[0];
        auto q = fair(mean, c.normal(curve.pin));
        std::array<Vec3f, stations> check;
        resample(q, check);
        float cost = 0;
        for (int i = 0; i < stations; ++i) {
            const float err = length(check[i] - x.p[i]) / x.arc;
            if (err > .28f)
                return false;
            cost += err / stations;
        }
        ArcStations arc;
        arc.set(donor);
        const float fraction = arc.distance[curve.scalp_gather_end] / arc.distance.back();
        if (cost > .097f || !finish_master(c, curve, donor, curve.pin, q, fraction, m))
            return false;
        m.domain = lane.domain;
        m.ahoge = lane.ahoge;
        m.quality *= (.67f + .33f * std::min(1.f, std::log10(1.f + support))) * std::exp(-5 * cost);
        return true;
    }

    // Some minor braid phases have only ridge-straddling exemplars. Search
    // nearby triangles on the original bank for the least displaced launch
    // that clears the cap before winding over the part. Preserve the measured
    // distal phase instead of reflecting it or borrowing the other braid.
    bool boundary_medoid(int row, Master &m) const {
        const auto &lane = lanes[row];
        const auto &curve = d.curves[row];
        const auto &x = lane.track;
        ArcStations arc;
        arc.set(path(row));
        const float fraction = arc.distance[curve.scalp_gather_end] / arc.distance.back();
        if (finish_master(c, curve, path(row), curve.pin, fair(x.p, c.normal(curve.pin)), fraction, m)) {
            m.domain = lane.domain;
            m.ahoge = lane.ahoge;
            return true;
        }
        if (c.a.scalp.is_explicit)
            return false;
        const auto &mesh = c.a.scalp.mesh;
        const auto bank = domains[lane.domain][0];
        std::vector<std::pair<float, int>> sites;
        for (int i = 0; i < int(mesh.triangles.size()); ++i) {
            const auto &tri = mesh.triangles[i];
            const auto root = c.local((mesh.vertices[tri[0]] + mesh.vertices[tri[1]] + mesh.vertices[tri[2]]) * (1.f / 3));
            const float dist = length(root - x.p[0]);
            if (dist < .32f && std::all_of(tri.begin(), tri.end(), [&](int j) { return c.bank(c.local(mesh.vertices[j])) == bank; }))
                sites.emplace_back(dist, i);
        }
        std::sort(sites.begin(), sites.end());
        float best = INFINITY;
        for (auto [distance, face] : sites) {
            const ScalpPin pin{face, {1.f / 3, 1.f / 3, 1.f / 3}};
            const auto root = c.local(scalp_pin_position(c.a.scalp, pin));
            for (float shell : {1.335f, 1.36f, 1.39f}) {
                for (int handoff : {1, 4, 6, 9}) {
                    auto line = x.p;
                    for (int i = 0; i < handoff; ++i)
                        line[i] = mix(root, x.p[handoff], float(i) / handoff);
                    // Clearance is needed only where the approach crosses
                    // the part. Inflating the entire plait makes a halo.
                    for (int i = 1; i < stations; ++i) {
                        if (c.bank(line[i]) != bank || (i + 1 < stations && c.bank(line[i + 1]) != bank))
                            line[i] = unit(line[i]) * std::max(shell, length(line[i]));
                    }
                    const auto q = fair(line, c.normal(pin));
                    Master trial;
                    if (!finish_master(c, curve, path(row), pin, q, fraction, trial))
                        continue;
                    float cost = .45f * distance;
                    for (int j = 0; j < stations; ++j)
                        cost += length(trial.track.p[j] - x.p[j]) / stations;
                    if (cost < best) {
                        m = std::move(trial);
                        m.domain = lane.domain;
                        best = cost;
                    }
                }
            }
        }
        return std::isfinite(best);
    }

    std::vector<Master> candidates(int budget, const SolveOptions &o) const {
        std::vector<std::pair<float, int>> order;
        for (int i = 0; i < int(lanes.size()); ++i) {
            const auto &lane = lanes[i];
            if (!lane.clean || render[lane.domain].empty())
                continue;
            const float weight = (lane.tied || length(lane.track.p.back()) > 3.8f) ? 2.8f :
                                 unsigned(i) < d.guide_curve_count ? 2.6f : 1.f;
            order.emplace_back(-std::log(draw(o.seed + unsigned(i))) * std::sqrt(float(groups[lane.group].size())) / weight, i);
        }
        // Many converging launch sites share a single admissible shaft.
        // Draw a wider pool for gathers before applying the tube constraint.
        const bool tied = c.basins && c.flow && !c.flow->tail_ties.empty();
        const bool updo = c.basins && c.flow && c.flow->has_updo_bun;
        const auto size = std::min(order.size(), std::size_t(budget * (tied ? 64 : updo ? 32 : 19)));
        std::partial_sort(order.begin(), order.begin() + size, order.end());
        std::vector<Master> pool(size);
        parallel_ranges(size, o.thread_count, 32, [&](auto first, auto last) {
            for (auto i = first; i < last; ++i)
                if (!fit(order[i].second, pool[i]))
                    pool[i].path.clear();
        });
        std::erase_if(pool, [](const auto &m) { return m.path.empty(); });
        std::vector<int> count(domains.size());
        for (const auto &m : pool)
            ++count[m.domain];
        for (int k = 0; k < int(domains.size()); ++k) {
            if (count[k] || render[k].empty())
                continue;
            // Search a stratified set even if the rare cell lost every draw.
            const auto &rows = render[k];
            const auto step = std::max<std::size_t>(1, rows.size() / 48);
            for (std::size_t i = 0; i < rows.size() && count[k] < 16; i += step) {
                Master m;
                if (boundary_medoid(rows[i], m)) {
                    pool.push_back(std::move(m));
                    ++count[k];
                }
            }
        }
        return pool;
    }
};

// One unknown per (triangle, domain), including coincident layers. A field
// edge is a shared chart edge, never a Euclidean shortcut across a fold.
struct RootField {
    struct Site {
        int face{}, domain{}, votes{};
        Vec3f normal{}, data{}, tangent{}, next{};
        std::vector<int> neighbors;
    };
    struct Face {
        Vec3f center{};
        float area{}, distance{INFINITY};
        int owner{-1}, votes{}, parent{-1};
        bool roofed{};
        std::vector<int> adjacent;
    };
    const Population &pop;
    const Chart &c;
    std::map<int, Face> faces;
    std::map<std::pair<int,int>, int> index;
    std::vector<Site> sites;
    std::vector<float> area, quota, spacing;

    Site &site(int face, int domain) {
        auto [it, fresh] = index.try_emplace({face, domain}, int(sites.size()));
        if (fresh)
            sites.push_back({face, domain, 0, c.normal(ScalpPin{face})});
        return sites[it->second];
    }
    RootField(const Population &p, const FlowAndFeatures &flow, int budget)
        : pop(p), c(p.c), area(p.domains.size()), quota(area), spacing(area) {
        const auto &mesh = c.a.scalp.mesh;
        // Explicit charts can be arbitrarily large. Their authored follicles
        // already carry a roof witness. Only build their occupied subgraph.
        for (unsigned i = p.d.guide_curve_count; i < p.lanes.size(); ++i) {
            const auto &lane = p.lanes[i];
            if (lane.ahoge)
                continue;
            const int face = p.d.curves[i].pin.triangle;
            auto &s = site(face, lane.domain);
            s.data = s.data + lane.stem;
            auto &f = faces[face];
            if (++s.votes > f.votes) {
                f.votes = s.votes;
                f.owner = lane.domain;
            }
        }
        if (!c.a.scalp.is_explicit) {
            for (int i = 0; i < int(mesh.triangles.size()); ++i) {
                const auto [a,b,d] = mesh.triangles[i];
                const auto center = (mesh.vertices[a] + mesh.vertices[b] + mesh.vertices[d]) * (1.f / 3);
                // Same bidirectional roof witness as the rooted follicle sampler.
                if (!aperture_zone(c.a, center) && card_follicle_footprint(c.a, center))
                    faces[i].roofed = true;
            }
        }
        std::map<std::pair<int,int>, int> edges_by_vertex;
        using Visit = std::pair<float,int>;
        std::priority_queue<Visit, std::vector<Visit>, std::greater<>> wave;
        for (auto &[id, f] : faces) {
            const auto &tri = mesh.triangles[id];
            const auto a = c.local(mesh.vertices[tri[0]]), b = c.local(mesh.vertices[tri[1]]),
                       d = c.local(mesh.vertices[tri[2]]);
            f.center = (a + b + d) * (1.f / 3);
            f.area = .5f * length(cross(b - a, d - a));
            if (f.owner >= 0) {
                f.distance = 0;
                wave.emplace(0.f, id);
            }
            for (int j = 0; j < 3; ++j) {
                const auto key = std::minmax(tri[j], tri[(j + 1) % 3]);
                auto [it, fresh] = edges_by_vertex.try_emplace(key, id);
                if (fresh)
                    continue;
                auto &other = faces.at(it->second);
                if (c.bank(f.center) != c.bank(other.center))
                    continue;
                f.adjacent.push_back(it->second);
                other.adjacent.push_back(id);
            }
        }
        // A bounded geodesic Voronoi extension labels empty roofed faces.
        // A seed may only grow onto its own bank and connected island.
        while (!wave.empty()) {
            const auto [dist, id] = wave.top();
            wave.pop();
            const auto &f = faces.at(id);
            if (dist != f.distance)
                continue;
            // Add only the settled label. A superseded tentative owner must
            // not leave a bridge through the winning basin's field.
            if (f.parent >= 0) {
                auto &target = site(id, f.owner);
                const auto &source = sites[index.at({f.parent, f.owner})];
                target.data = transport_section(source.data, source.normal, target.normal);
            }
            for (int j : f.adjacent) {
                auto &g = faces.at(j);
                const float next = dist + length(g.center - f.center);
                if (next >= g.distance || next > .60f || c.bank(g.center) != p.domains[f.owner][0])
                    continue;
                g.distance = next;
                g.owner = f.owner;
                g.parent = id;
                wave.emplace(next, j);
            }
        }
        for (const auto &[id, f] : faces)
            if (f.owner >= 0 && (f.roofed || c.a.scalp.is_explicit))
                area[f.owner] += f.area;
        for (auto &s : sites) {
            const auto &f = faces.at(s.face);
            const int sink = p.domains[s.domain][5];
            s.data = unit(s.data);
            if (sink >= 0) {
                const auto v = flow.tail_ties[sink].center * (1.f / c.radius) - f.center;
                s.data = unit(s.data + unit(v - s.normal * dot(v, s.normal)) * .35f);
            }
            s.tangent = s.data;
            for (int id : f.adjacent) {
                const auto it = index.find({id, s.domain});
                if (it != index.end() && dot(s.normal, sites[it->second].normal) > .5f)
                    s.neighbors.push_back(it->second);
            }
        }
        // Robust Jacobi updates, in fixed face/edge order. Low-confidence
        // empty faces follow the field, dense donors retain directional bias.
        for (int pass = 0; pass < 6; ++pass) {
            for (auto &s : sites) {
                auto sum = s.data * (.35f + std::min(2.f, .35f * std::sqrt(float(s.votes))));
                for (int j : s.neighbors) {
                    const auto &other = sites[j];
                    const auto t = transport_section(other.tangent, other.normal, s.normal);
                    sum = sum + t * (1.f / std::sqrt(1.f + 4.f * (1.f - std::min(1.f, dot(t, s.tangent)))));
                }
                s.next = unit(sum);
            }
            for (auto &s : sites)
                s.tangent = s.next;
        }
        const float total = std::accumulate(area.begin(), area.end(), 0.f);
        const float renders = float(p.d.curves.size() - p.d.guide_curve_count);
        for (std::size_t k = 0; k < area.size(); ++k) {
            if (p.render[k].empty())
                continue;
            const float support = float(p.render[k].size()) / renders;
            quota[k] = std::max(1.f, budget * (.58f * support + .42f * (total > 0 ? area[k] / total : support)));
            if (p.domains[k][1] == MTG_UPDO_COIL || p.domains[k][2] >= 0)
                quota[k] = std::max(quota[k], std::min(float(p.render[k].size()), .025f * budget));
            spacing[k] = std::max(2.f * c.mm, std::sqrt(area[k] / quota[k]));
        }
    }

    // A cubic Hermite displacement dies before the gather handle. Ordinary
    // cap ramps have no physical throat. For a new follicle only, let their
    // displacement decay over the stem, keeping the distal lock unchanged.
    static bool prefix(const Population &pop, const Master &src, const ScalpPin &pin, Vec3f field, Master &out) {
        const auto &c = pop.c;
        const int join = int(src.curve.scalp_gather_end);
        int handle = join - 1;
        const auto root = scalp_pin_position(c.a.scalp, pin);
        const auto n = c.normal(pin);
        const auto delta = root - src.path[0].sample.position;
        const auto &domain = pop.domains[src.domain];
        if (sq(delta) > 0 && !c.a.scalp.is_explicit && domain[1] <= MTG_UPDO_CAP &&
            domain[2] < 0 && domain[5] < 0 && !src.forward) {
            const float step = src.track.arc / float(src.path.size() - 1);
            handle = std::max(handle, std::clamp(int(std::ceil(45.f * c.mm / step)), 3, 7));
        }
        if (handle < 1 || (handle == 1 && sq(delta) == 0) || c.bank(c.local(root)) != pop.domains[src.domain][0])
            return false;
        const auto chord = src.path[handle].sample.position - root;
        const auto toward = unit(chord - n * dot(chord, n));
        const auto tangent = unit(toward * .40f + field * .60f);
        const auto old = src.path[1].sample.position - src.path[0].sample.position;
        const float pitch = std::clamp(dot(unit(old), n), .32f, .68f);
        const auto target = (tangent * std::sqrt(1.f - pitch * pitch) + n * pitch) * length(old);
        out = src;
        out.curve.pin = pin;
        out.curve.pin.uv = scalp_pin_uv(c.a.scalp, pin.triangle, pin.barycentric);
        out.path[0].sample.position = root;
        const auto h00 = [](float t) { return (1 - t) * (1 - t) * (1 + 2 * t); };
        const auto h10 = [](float t) { return t * (1 - t) * (1 - t); };
        if (handle > 1) {
            const float u = 1.f / handle;
            const auto slope = (delta * (1 - h00(u)) + target - old) * (1.f / h10(u));
            for (int i = 1; i < handle; ++i) {
                const float t = float(i) / handle;
                auto &x = out.path[i].sample.position;
                x = x + delta * h00(t) + slope * h10(t);
            }
        }
        Line q;
        for (const auto &point : out.path)
            q.push_back(c.local(point.sample.position));
        const float quality = shape_quality(q, join, n, src.curve.updo_region == MTG_UPDO_COIL);
        if (!quality)
            return false;
        for (int i = 0; i < handle; ++i) {
            auto &p = out.path[i].sample;
            const auto end = out.path[i + 1].sample.position;
            if (crosses_part(c.a, p.position, end) || !scalp_approach_supported(c.a, p.position, end))
                return false;
            p.outward = n;
            p.support = {};
        }
        const auto launch = unit(q[1] - q[0]);
        out.launch = unit(launch - n * dot(launch, n));
        out.quality *= quality;
        return dot(out.launch, field) > .1f && certify_master(c, out);
    }

    void augment(std::vector<Master> &pool, unsigned threads) const {
        std::vector<std::vector<int>> rows(area.size());
        for (int i = 0; i < int(pool.size()); ++i)
            if (!pool[i].ahoge)
                rows[pool[i].domain].push_back(i);
        parallel_ranges(pool.size(), threads, 32, [&](auto first, auto last) {
            for (auto i = first; i < last; ++i) {
                auto &m = pool[i];
                const auto at = index.find({m.curve.pin.triangle, m.domain});
                if (m.ahoge || at == index.end())
                    continue;
                const auto t = sites[at->second].tangent;
                Master trial;
                if (prefix(pop, m, m.curve.pin, t, trial) && dot(trial.launch, t) > dot(m.launch, t) &&
                    shape_distance(trial.track, m.track) <= .014f)
                    m = std::move(trial);
                const auto v = at_distance(m.track.p, 45.f * c.mm) - m.track.p[0];
                const auto n = sites[at->second].normal;
                const auto stem = unit(v - n * dot(v, n));
                m.quality *= .68f + .14f * dot(m.launch, t) + .18f * dot(stem, t);
            }
        });
        std::vector<int> targets;
        for (int i = 0; i < int(sites.size()); ++i) {
            const auto &s = sites[i];
            const auto &f = faces.at(s.face);
            if (s.domain == f.owner && c.bank(f.center) == pop.domains[s.domain][0] &&
                (f.roofed || (c.a.scalp.is_explicit && f.area > .25f * spacing[s.domain] * spacing[s.domain])))
                targets.push_back(i);
        }
        std::vector<Master> fill(targets.size());
        parallel_ranges(fill.size(), threads, 32, [&](auto first, auto last) {
            for (auto i = first; i < last; ++i) {
                const auto &s = sites[targets[i]];
                const auto &f = faces.at(s.face);
                if (c.a.scalp.is_explicit && !card_follicle_footprint(c.a, c.canonical(f.center)))
                    continue;
                const ScalpPin pin{s.face, {1.f / 3, 1.f / 3, 1.f / 3}};
                std::vector<std::pair<float,int>> near;
                for (int id : rows[s.domain]) {
                    const auto &m = pool[id];
                    const float gap = length(f.center - m.track.p[0]);
                    if (gap < .42f * spacing[s.domain]) {
                        near.clear();
                        break;
                    }
                    if (gap < .46f)
                        near.emplace_back(gap, id);
                }
                const auto count = std::min<std::size_t>(near.size(), 12);
                std::partial_sort(near.begin(), near.begin() + count, near.end());
                for (std::size_t k = 0; k < count; ++k) {
                    Master trial;
                    if (prefix(pop, pool[near[k].second], pin, s.tangent, trial)) {
                        fill[i] = std::move(trial);
                        break;
                    }
                }
            }
        });
        for (auto &m : fill)
            if (!m.path.empty())
                pool.push_back(std::move(m));
    }
};

struct Segment { Vec3f start, direction; float size; bool stem{}; int owner{-1}; };
// Closest pair on finite chords (including endpoint/edge contacts).
bool contact(const Segment &a, const Segment &b, float limit) {
    const auto delta = a.start - b.start;
    const float da = dot(delta, a.direction), db = dot(delta, b.direction);
    const float co = std::clamp(dot(a.direction, b.direction), -1.f, 1.f);
    // Cross products avoid cancellation in 1-cos² for nearly parallel
    // stems. In the collinear case the two clamps project onto the overlap.
    const auto axis = cross(a.direction, b.direction);
    const float det = sq(axis);
    const float along = det > .1f ? (co * db - da) / (1.f - co * co) :
                        det > 1.e-14f ? dot(cross(b.direction, delta), axis) / det : 0.f;
    float s = std::clamp(along, 0.f, a.size);
    const float t = std::clamp(db + s * co, 0.f, b.size);
    s = std::clamp(co * t - da, 0.f, a.size);
    return sq(delta + a.direction * s - b.direction * t) <= limit * limit;
}

// Lazy conflict graph. Only a candidate reaching the head of the queue needs
// to be flattened, and it need only be compared to already accepted splines.
struct Selection {
    const Chart &chart;
    float mm, pitch;
    std::vector<Master> chosen;
    std::vector<Master> reserve;
    std::unordered_map<CellKey, std::vector<Segment>, CellHasher> grid;
    explicit Selection(const Chart &c) : chart(c), mm(c.basins ? c.scene_mm : std::clamp(c.scene_mm, .0005f, .025f)),
        pitch(7.5f * mm + 2.f * (c.basins ? std::max(c.mm, mm) : mm)) {}

    void flatten(Vec3f a, Vec3f b, Vec3f c, Vec3f d, std::vector<Segment> &out, int depth = 0) const {
        const auto v = d - a;
        const float l = length(v), flat = .035f * mm;
        if (depth < 18 && (l > 7.5f * mm || sq(b - a - v * (1.f / 3)) > flat * flat ||
                          sq(c - a - v * (2.f / 3)) > flat * flat)) {
            const auto p = (a + b) * .5f, q = (b + c) * .5f, r = (c + d) * .5f;
            const auto left = (p + q) * .5f, right = (q + r) * .5f, middle = (left + right) * .5f;
            flatten(a, p, left, middle, out, depth + 1);
            flatten(middle, right, r, d, out, depth + 1);
        } else if (l > 1e-9f)
            out.push_back({a, v * (1 / l), l});
    }
    CellKey cell(const Segment &s) const {
        return cell_at(s.start + s.direction * (.5f * s.size), pitch, false);
    }
    bool same_group(const Master &x, const Master &m) const {
        if (x.domain == m.domain)
            return true;
        if (!chart.basins)
            return false;
        return chart.bank(x.track.p[0]) == chart.bank(m.track.p[0]) &&
               x.curve.updo_region == m.curve.updo_region &&
               x.curve.braid_bundle == m.curve.braid_bundle &&
               x.curve.foreground_tier == m.curve.foreground_tier &&
               chart.collar_basin(x.curve, x.path) == chart.collar_basin(m.curve, m.path);
    }
    bool accept(Master &m, int replacing = -1) {
        const auto n = chart.normal(m.curve.pin);
        for (const auto &x : chosen) {
            if (replacing >= 0 && &x == &chosen[replacing])
                continue;
            const float gap = length(x.track.p[0] - m.track.p[0]);
            const bool same = same_group(x, m);
            if (gap < (chart.basins && same ? std::max(.016f, 2.f * chart.mm) : .016f))
                return false;
            if (gap < 6.01f * (chart.basins ? std::max(mm, chart.mm) : mm) && dot(x.launch, m.launch) < -.498f &&
                (x.domain == m.domain || (chart.basins && chart.bank(x.track.p[0]) == chart.bank(m.track.p[0]) &&
                 x.curve.updo_region == m.curve.updo_region && x.curve.braid_bundle == m.curve.braid_bundle &&
                 x.curve.foreground_tier == m.curve.foreground_tier)))
                return false;
            if (chart.basins && same && gap < 8.f * chart.mm) {
                const auto nx = chart.normal(x.curve.pin);
                const auto t = transport_section(x.launch, nx, n);
                if (dot(t, m.launch) < -.15f)
                    return false;
            }
        }
        std::vector<Segment> segments;
        for (unsigned i = 0; i + 3 < m.path.size(); ++i) {
            const auto [a, b, c, d] = guide_bezier_span(m.path, i);
            flatten(chart.local(a), chart.local(b), chart.local(c), chart.local(d), segments);
        }
        if (chart.basins) {
            float arc = 0;
            unsigned station = 0;
            constexpr float offsets[] = {5, 12, 25};
            for (auto &s : segments) {
                if (arc >= 25.f * chart.mm)
                    break;
                s.stem = true;
                while (station < 3 && offsets[station] * chart.mm <= arc + s.size) {
                    m.stem[station] = s.start + s.direction * (offsets[station] * chart.mm - arc);
                    ++station;
                }
                arc += s.size;
            }
            while (station < 3)
                m.stem[station++] = m.track.p.back();
            for (const auto &x : chosen) {
                if (replacing >= 0 && &x == &chosen[replacing])
                    continue;
                const auto sep = m.track.p[0] - x.track.p[0];
                if (!same_group(x, m) || sq(sep) > 64.05f * chart.mm * chart.mm)
                    continue;
                const auto nx = chart.normal(x.curve.pin);
                const auto mid = unit(n + nx);
                const auto fm = transport_section(m.launch, n, mid);
                const auto fx = transport_section(x.launch, nx, mid);
                const auto flow_sum = fm + fx;
                if (sq(flow_sum) < 1e-4f)
                    continue;
                // Enforce transverse (lateral) non-crossing across the stream so
                // upstream-to-downstream vertical shingling into buns/ties is preserved.
                auto lateral = unit(cross(mid, unit(flow_sum)));
                const float lat_root = dot(sep, lateral);
                if (std::abs(lat_root) < 1.f * chart.mm)
                    continue;
                if (lat_root < 0.f)
                    lateral = lateral * -1.f;
                const auto left = transport_section(lateral, mid, n);
                const auto right = transport_section(lateral, mid, nx);
                for (unsigned j = 0; j < 3; ++j) {
                    const float separation = std::abs(lat_root) + dot(m.stem[j] - m.track.p[0], left) -
                                             dot(x.stem[j] - x.track.p[0], right);
                    if (separation < -.10f * chart.mm || dot(m.stem[j] - x.stem[j], lateral) < -.10f * chart.mm)
                        return false;
                }
            }
        }
        // Integrate near-coincident shaft length on the actual cubic chords.
        // Stations need not agree: two roots can feed the very same stroke
        // several centimeters apart. Count a chord once per neighbor, even
        // when it overlaps multiple subdivisions of that neighbor.
        struct Coverage { float arc{}; const Segment *last{}; };
        std::vector<Coverage> coverage(chosen.size());
        float walked = 0.f;
        // Legacy whole-curve guard is in scene mm across all layers. All-angle
        // calibrated stem gauge applies within the same interpolation group so
        // overlapping updo/braid/fringe layers do not block each other's roots.
        for (const auto &s : segments) {
            auto k = cell(s);
            const auto mid = s.start + s.direction * (.5f * s.size);
            walked += s.size;
            for (int x = -1; x <= 1; ++x)
                for (int y = -1; y <= 1; ++y)
                    for (int z = -1; z <= 1; ++z) {
                        const auto it = grid.find({k.x + x, k.y + y, k.z + z, 0});
                        if (it != grid.end())
                            for (const auto &other : it->second) {
                                if (other.owner == replacing)
                                    continue;
                                const float co = dot(s.direction, other.direction);
                                const bool stem = s.stem && other.stem && other.owner >= 0 &&
                                                  same_group(chosen[other.owner], m);
                                if (stem && contact(s, other, 1.18f * chart.mm))
                                    return false;
                                if (co <= .001f && co >= -.767f && contact(s, other, 1.51f * mm))
                                    return false;
                                if (chart.basins && walked > .24f * m.track.arc) {
                                    auto &hit = coverage[other.owner];
                                    const auto offset = mid - other.start;
                                    const auto t = std::clamp(dot(offset, other.direction), 0.f, other.size);
                                    // Both flattened curves contribute chord error. Keep
                                    // the same 0.1 mm allowance as the export filter.
                                    const float radius = 2.1f * chart.mm;
                                    if (hit.last != &s && sq(offset - other.direction * t) < radius * radius) {
                                        hit.last = &s;
                                        hit.arc += s.size;
                                        // Half of the distal three quarters, with a
                                        // small margin for the end chords of a run.
                                        if (hit.arc > .34f * std::min(m.track.arc, chosen[other.owner].track.arc))
                                            return false;
                                    }
                                }
                            }
                    }
        }
        const int owner_id = replacing >= 0 ? replacing : int(chosen.size());
        if (replacing >= 0)
            for (auto &[_, bucket] : grid)
                std::erase_if(bucket, [&](const Segment &s) { return s.owner == replacing; });
        for (auto &s : segments) {
            s.owner = owner_id;
            grid[cell(s)].push_back(s);
        }
        if (replacing >= 0)
            chosen[replacing] = std::move(m);
        else
            chosen.push_back(std::move(m));
        return true;
    }
};

// The last row of the inferred cap often has no render votes. Move a
// redundant, nearby cap pin partway into a large void instead of cloning
// its lock (an identical driver would be discarded during rebind).
bool relax_voids(const Population &pop, Selection &selection, std::span<const int> remap) {
    const auto &c = pop.c;
    if (c.a.scalp.is_explicit || c.a.explicit_head || selection.chosen.size() < 64)
        return false;
    struct Void { float gap; Vec3f center; };
    std::vector<Void> holes;
    const auto &mesh = c.a.scalp.mesh;
    for (const auto &[a, b, d] : mesh.triangles) {
        const auto p = c.local((mesh.vertices[a] + mesh.vertices[b] + mesh.vertices[d]) * (1.f / 3));
        float gap = INFINITY;
        for (int i = 0; i < int(selection.chosen.size()); ++i)
            if (remap[i] >= 0)
                gap = std::min(gap, sq(selection.chosen[i].track.p[0] - p));
        if (gap > 22.f * 22.f * c.mm * c.mm)
            holes.push_back({std::sqrt(gap), p});
    }
    std::stable_sort(holes.begin(), holes.end(), [](auto a, auto b) { return a.gap > b.gap; });
    std::vector<int> moved;
    for (const auto &hole : holes) {
        if (moved.size() >= 12)
            break;
        if (std::ranges::any_of(moved, [&](int i) {
                return length(selection.chosen[i].track.p[0] - hole.center) < 21.f * c.mm;
            }))
            continue;
        std::vector<std::pair<float, int>> near;
        for (int i = 0; i < int(selection.chosen.size()); ++i) {
            const auto &m = selection.chosen[i];
            const auto &domain = pop.domains[m.domain];
            if (remap[i] < 0 || m.ahoge || m.forward || domain[1] > MTG_UPDO_CAP || domain[2] >= 0 || domain[5] >= 0 ||
                std::ranges::find(moved, i) != moved.end() || c.bank(hole.center) != domain[0])
                continue;
            const float gap = length(m.track.p[0] - hole.center);
            if (gap <= hole.gap + 10.f * c.mm)
                near.emplace_back(gap, i);
        }
        std::sort(near.begin(), near.end());
        for (auto [gap, i] : near) {
            const auto &m = selection.chosen[i];
            const auto root = m.track.p[0];
            if (!std::ranges::any_of(selection.chosen, [&](const Master &x) {
                    return &x != &m && length(x.track.p[0] - root) < 14.f * c.mm;
                }))
                continue;
            for (float reach : {15.f, 10.f, 7.f}) {
                const auto target = mix(root, hole.center, std::min(.50f, reach * c.mm / gap));
                const auto pin = pin_to_scalp(c.a.scalp, c.canonical(target), .08f * c.radius);
                if (!pin)
                    continue;
                const auto position = scalp_pin_position(c.a.scalp, *pin);
                // The conservative brow box also overlaps the temples. Stay
                // on the lateral cap and never bridge an open facial cavity.
                if ((aperture_zone(c.a, position) && std::abs(c.local(position).y) < .61f) ||
                    !scalp_approach_supported(c.a, c.canonical(root), position))
                    continue;
                const auto n = c.normal(*pin);
                if (dot(n, c.normal(m.curve.pin)) < .8f)
                    continue;
                Master trial;
                if (!RootField::prefix(pop, m, *pin, transport_section(m.launch, c.normal(m.curve.pin), n), trial) ||
                    shape_distance(trial.track, m.track) >= .025f || !selection.accept(trial, i))
                    continue;
                moved.push_back(i);
                break;
            }
            if (!moved.empty() && moved.back() == i)
                break;
        }
    }
    return !moved.empty();
}

// Squared shape distance in the same normalized-arc representation used by
// binding. A cheaper projection suffices for the facility-location graph.
float shape_distance(const Track &a, const Track &b) {
    float cost = .27f * sq(a.p[0] - b.p[0]) + sq(a.p.back() - b.p.back()) / 7.f;
    for (int i = 0; i < edges; i += 4)
        cost += sq(a.p[i] - b.p[i]) / 7.f + .018f * sq(a.t[i] - b.t[i]);
    return cost;
}

void select_spines(const Population &pop, int budget, const FlowAndFeatures &flow, const SolveOptions &o,
                   Selection &result) {
    auto pool = pop.candidates(budget, o);
    std::optional<RootField> field;
    if (pop.c.basins) {
        field.emplace(pop, flow, budget);
        field->augment(pool, o.thread_count);
    }
    std::vector<std::vector<int>> eligible(pop.domains.size());
    for (int i = 0; i < int(pool.size()); ++i)
        eligible[pool[i].domain].push_back(i);
    // Stratified, saturating coverage of dense *render* trajectories. Top-36
    // sparsification is only for selection, never for the final assignment.
    const auto first_render = pop.d.guide_curve_count;
    const auto stride = std::max<std::size_t>(1, (pop.lanes.size() - first_render) / 6000);
    using Offers = std::vector<std::pair<float, int>>;
    std::vector<Offers> graph((pop.lanes.size() - first_render + stride - 1) / stride);
    parallel_ranges(graph.size(), o.thread_count, 32, [&](auto first, auto last) {
        Offers offers;
        for (auto i = first; i < last; ++i) {
            const auto &lane = pop.lanes[first_render + i * stride];
            offers.clear();
            for (auto j : eligible[lane.domain])
                offers.emplace_back(shape_distance(lane.track, pool[j].track), j);
            if (offers.size() > 36) {
                std::nth_element(offers.begin(), offers.begin() + 36, offers.end());
                offers.resize(36);
            }
            for (auto [cost, j] : offers)
                graph[i].emplace_back(std::exp(-std::sqrt(cost) / .29f), j);
        }
    });
    struct Score {
        float gain{}, root{1e6f}, regional{1e6f}, shape{1e6f};
        Offers served;
    };
    std::vector<Score> score(pool.size());
    std::vector<float> best(graph.size());
    for (int i = 0; i < int(graph.size()); ++i)
        for (auto [v, j] : graph[i]) {
            score[j].gain += v;
            score[j].served.emplace_back(v, i);
        }
    std::vector<int> covered(pop.domains.size());
    std::vector<bool> has_ahoge(pop.domains.size());
    std::vector<float> balance(pop.domains.size());
    std::vector<int> live(pool.size());
    std::iota(live.begin(), live.end(), 0);
    while (!live.empty() && int(result.chosen.size()) < budget) {
        for (int k = 0; k < int(balance.size()); ++k) {
            const float demand = (float(pop.render[k].size()) + 80) / (covered[k] + 2);
            balance[k] = std::clamp(std::pow(demand / 115, .18f), .5f, 1.75f);
            if (field)
                balance[k] *= std::clamp(std::sqrt((field->quota[k] + 1) / (covered[k] + 1)), .78f, 1.32f);
        }
        float high = -1;
        std::size_t pick = 0;
        for (std::size_t j = 0; j < live.size(); ++j) {
            const int i = live[j], k = pool[i].domain;
            const auto &s = score[i];
            const float diversity = .15f + std::min(.9f, std::sqrt(s.shape)) + .45f * std::min(.30f, std::sqrt(s.root));
            float value = (.55f + .45f * pool[i].quality) * diversity * balance[k] *
                (.47f + std::pow(std::clamp(s.gain, 0.f, 12.f), .69f));
            if (field) {
                // Soft Poisson exclusion: a rare phase, swept updo cap lock, or
                // long tail lock earns its slot without starving 3D shape coverage.
                const float gap = std::sqrt(s.regional) / field->spacing[k];
                if (length(pool[i].track.p.back()) > 3.95f) {
                    // Sparse solves have fewer representatives of the long
                    // winding phases. Preserve reach as the budget shrinks.
                    value *= 3.25f + 1.05f * std::min(1.6f, gap) +
                             std::clamp(480.f / budget - 1.f, 0.f, 1.f);
                } else if (pool[i].curve.updo_region >= 0 || s.shape > .30f) {
                    const float floor = std::clamp(.28f + 1.85f * std::sqrt(s.shape), .28f, .92f);
                    value *= floor + (1.f - floor + .28f) * std::min(1.8f, gap);
                } else {
                    value *= .28f + .72f * std::min(1.8f, gap);
                }
                // Different layers share the same scalp. Saturate the reward
                // for a vacant footprint independently of distal lock rarity.
                const float gap_mm = std::sqrt(s.root) / pop.c.mm;
                value *= .78f + .22f * std::min(1.f, gap_mm / 8.f);
                value += .42f * std::clamp((gap_mm - 12.f) / 10.f, 0.f, 2.f);
                // A full cap can still have a large hole within a tier:
                // roots from another tier cannot drive its followers.
                if (!flow.tail_ties.empty() && covered[k])
                    value += 1.8f * std::clamp((std::sqrt(s.regional) - .22f) / .18f, 0.f, 1.f);
            }
            if (pool[i].forward)
                value *= 1.48f;
            // Secure rare banks and phases before a common cell can exclude
            // their only admissible roots by Poisson or cubic conflicts.
            if (!covered[k])
                value += 100.f + 100.f / float(eligible[k].size());
            if (pool[i].ahoge && !has_ahoge[k])
                value += 20.f;
            if (value > high) {
                high = value;
                pick = j;
            }
        }
        const auto id = live[pick];
        live[pick] = live.back();
        live.pop_back();
        if (!result.accept(pool[id])) {
            // A temporarily conflicting candidate may become admissible
            // when rebind frees its neighbor. Try these after the live set.
            if (field)
                result.reserve.push_back(std::move(pool[id]));
            continue;
        }
        const auto &selected = result.chosen.back();
        ++covered[selected.domain];
        if (selected.ahoge)
            has_ahoge[selected.domain] = true;
        for (auto [value, i] : score[id].served) {
            if (value <= best[i])
                continue;
            for (auto [other, j] : graph[i])
                score[j].gain -= std::max(0.f, std::min(value, other) - best[i]);
            best[i] = value;
        }
        std::erase_if(live, [&](int j) {
            auto &s = score[j];
            const auto &x = pool[j];
            s.root = std::min(s.root, sq(x.track.p[0] - selected.track.p[0]));
            if (s.root < .016f * .016f)
                return true;
            if (selected.domain == x.domain) {
                s.regional = std::min(s.regional, sq(x.track.p[0] - selected.track.p[0]));
                s.shape = std::min(s.shape, shape_distance(x.track, selected.track));
            }
            return false;
        });
    }
    if (field) {
        // Pop highest residual support and largest holes first on a rebind.
        const auto priority = [&](int i) {
            const auto &s = score[i];
            return std::pair{std::min(2.f, std::sqrt(s.regional) / field->spacing[pool[i].domain]) *
                             (1.f + std::max(0.f, s.gain)) * pool[i].quality, i};
        };
        std::sort(live.begin(), live.end(), [&](int i, int j) { return priority(i) < priority(j); });
        for (int i : live)
            result.reserve.push_back(std::move(pool[i]));
    }
}

float quantile(std::vector<float> values, float f) {
    const auto mid = values.begin() + std::ptrdiff_t(f * float(values.size() - 1));
    std::nth_element(values.begin(), mid, values.end());
    return *mid;
}
Vec3f median(const Line &p) {
    std::vector<float> x, y, z;
    for (auto v : p) {
        x.push_back(v.x);
        y.push_back(v.y);
        z.push_back(v.z);
    }
    return {quantile(x, .5f), quantile(y, .5f), quantile(z, .5f)};
}
float width(const Line &p, Vec3f center, float f) {
    std::vector<float> distances;
    for (auto v : p)
        distances.push_back(length(v - center));
    return quantile(std::move(distances), f);
}
struct Throat {
    int domain;
    Vec3f anchor;
};

// An elevated gather index alone is not evidence of a tie. Test convergence
// on the first outward shell crossing, then require a reopening distal fan.
std::vector<Throat> detect_throats(const Population &pop, const FlowAndFeatures &flow) {
    std::vector<Throat> out;
    const auto count = pop.d.guide_curve_count;
    for (int k = 0; k < int(pop.domains.size()); ++k) {
        const auto &domain = pop.domains[k];
        const int bank = domain[0], region = domain[1], braid = domain[2], tier = domain[3];
        const bool coil = region == MTG_UPDO_COIL && flow.has_updo_bun;
        const bool tail = region < 0 && braid < 0;
        if (tier != MTG_TIER_BODY || (!coil && !tail && braid < 0))
            continue;
        std::vector<const Track *> tracks;
        Line tips;
        std::vector<float> lengths;
        for (unsigned i = 0; i < count; ++i) {
            const auto &x = pop.lanes[i];
            if (x.domain != k || x.ahoge || (tail && (x.track.arc < 3.3f || length(x.track.p.back()) < 2.2f)))
                continue;
            tracks.push_back(&x.track);
            tips.push_back(x.track.p.back());
            lengths.push_back(x.track.arc);
        }
        if (tracks.size() < 15 || (tail && tracks.size() < .045f * count))
            continue;
        float spread = .22f;
        Vec3f anchor = pop.c.local(flow.updo_gather);
        if (!coil) {
            // A compact crown ribbon is not a hanging bundle.
            if (braid >= 0 && length(median(tips)) < 1.48f)
                continue;
            const float min_arc = tail ? 0.f : quantile(lengths, .48f);
            spread = 1e6f;
            for (int band = 0; band < (tail ? 1 : 7); ++band) {
                const float r = tail ? 1.35f : 1.12f + band * .06f;
                Line exits;
                int eligible = 0;
                for (auto x : tracks) {
                    if (x->arc < min_arc)
                        continue;
                    ++eligible;
                    for (int j = 0; j < stations; ++j) {
                        const auto p = x->p[j];
                        if (sq(p) < r * r)
                            continue;
                        const auto prev = x->p[std::max(0, j - 1)];
                        const float t = (r - length(prev)) / std::max(1e-6f, length(p) - length(prev));
                        exits.push_back(mix(prev, p, std::clamp(t, 0.f, 1.f)));
                        break;
                    }
                }
                if (exits.size() < (tail ? .78f : .67f) * eligible)
                    continue;
                const auto center = median(exits);
                const float w = width(exits, center, tail ? .70f : .65f);
                if (w < spread) {
                    anchor = center;
                    spread = w;
                }
            }
            if (spread >= (tail ? .255f : .30f) || (tail && width(tips, median(tips), .65f) <= 2.4f * spread))
                continue;
        }
        if (pop.c.bank(anchor) != bank)
            continue;
        int support = 0;
        for (auto x : tracks) {
            const auto &p = x->p;
            const auto it = std::min_element(p.begin(), p.end(), [&](auto l, auto r) { return sq(l - anchor) < sq(r - anchor); });
            support += it - p.begin() < 18 && length(*it - anchor) < std::clamp(2.7f * spread, .24f, .55f);
        }
        if (support >= 12)
            out.push_back({k, anchor});
    }
    return out;
}

// Build a shortest-path forest on the actual cap. Cut entire triangles along
// the ridge, not just edges, so interpolating a new pin cannot jump the part.
struct Forest {
    const Chart &c;
    Line vertices;
    std::vector<float> distance;
    std::vector<int> next, faces;
    int target{-1};
    Forest(const Chart &chart, Vec3f anchor, const Domain &domain) : c(chart) {
        const auto &mesh = c.a.scalp.mesh;
        const auto n = mesh.vertices.size();
        std::vector<std::vector<int>> graph(n);
        for (auto v : mesh.vertices)
            vertices.push_back(c.local(v));
        float best = INFINITY;
        for (int i = 0; i < int(mesh.triangles.size()); ++i) {
            const auto &tri = mesh.triangles[i];
            if (c.a.scalp.is_explicit && c.a.scalp.face_binding[i].island != domain[4])
                continue;
            if (std::any_of(tri.begin(), tri.end(), [&](int j) { return c.bank(vertices[j]) != domain[0]; }))
                continue;
            faces.push_back(i);
            for (auto j : tri) {
                for (auto k : tri)
                    if (j != k)
                        graph[j].push_back(k);
                const float gap = sq(vertices[j] - anchor);
                if (gap < best) {
                    best = gap;
                    target = j;
                }
            }
        }
        if (target < 0)
            return;
        using Node = std::pair<float, int>;
        std::priority_queue<Node, std::vector<Node>, std::greater<>> queue;
        distance.assign(n, INFINITY);
        next.assign(n, -1);
        distance[target] = 0;
        queue.emplace(0.f, target);
        while (!queue.empty()) {
            const auto [s, i] = queue.top();
            queue.pop();
            if (s > distance[i])
                continue;
            for (auto j : graph[i]) {
                const float cost = s + length(vertices[i] - vertices[j]);
                if (cost < distance[j]) {
                    distance[j] = cost;
                    next[j] = i;
                    queue.emplace(cost, j);
                }
            }
        }
    }
    Line route(const ScalpPin &pin) const {
        const auto root = c.local(scalp_pin_position(c.a.scalp, pin));
        const auto &tri = c.a.scalp.mesh.triangles[pin.triangle];
        const auto cost = [&](int i) { return distance[i] + length(vertices[i] - root); };
        int j = *std::min_element(tri.begin(), tri.end(), [&](int a, int b) { return cost(a) < cost(b); });
        if (cost(j) < .26f || cost(j) > 1.9f)
            return {};
        Line path{root};
        for (; j >= 0; j = next[j])
            path.push_back(vertices[j]);
        Line q(24);
        resample(path, q);
        for (int pass = 0; pass < 4; ++pass) {
            const auto old = q;
            for (int i = 1; i < 23; ++i)
                q[i] = old[i] * .5f + (old[i - 1] + old[i + 1]) * .25f;
        }
        for (int i = 1; i < 24; ++i)
            q[i] = q[i] + unit(q[i]) * (.055f * std::sin(1.82f * i / 23));
        return q;
    }
};

struct Entry {
    int owner, at;
    Vec3f leaving;
};

// Quintic Hermite bridge: match both tangent jets with zero second
// derivatives at the end of each straight approach. The subsequent clamped
// spline is C2 through the whole throat. Keep the individual lane phase.
void transition(Line &line, Vec3f end, Vec3f incoming, Vec3f outgoing) {
    const auto start = line.back();
    const float scale = length(end - start);
    for (int j = 1; j < 12; ++j) {
        const float t = j / 12.f, u = 1 - t;
        const float a = t * u * u * u * (1 + 3 * t), b = u * t * t * t * (1 + 3 * u);
        line.push_back(mix(start, end, ease(t)) + (incoming * a - outgoing * b) * scale);
    }
    line.push_back(end);
}

bool splice(const Chart &c, const Throat &h, const Master &owner, const Entry &entry,
            const ScalpPin &pin, const Line &route, Master &m) {
    const auto &p = owner.track.p;
    const auto neck = mix(h.anchor, p[entry.at], .4f);
    const auto offset = neck - p[entry.at];
    const auto tail = [&](int j) {
        const float u = float(j - entry.at) / (edges - entry.at);
        return p[j] + offset * (1.f - ease(u));
    };
    const auto start = route[19], end = tail(entry.at + 1);
    const auto axis = unit(end - start);
    const auto incoming = unit(start - route[16]), outgoing = unit(tail(entry.at + 2) - end);
    if (dot(incoming, outgoing) < -.48f || dot(axis, incoming) < -.1f || dot(axis, outgoing) < -.1f)
        return false;
    Line line(route.begin(), route.begin() + 20);
    float join = 0, arc = 0;
    transition(line, end, incoming, outgoing);
    for (int j = entry.at + 2; j <= edges; ++j)
        line.push_back(tail(j));
    float best = INFINITY;
    for (std::size_t i = 1; i < line.size(); ++i) {
        arc += length(line[i] - line[i - 1]);
        if (sq(line[i] - h.anchor) < best) {
            best = sq(line[i] - h.anchor);
            join = arc;
        }
    }
    auto q = fair(line, c.normal(pin));
    m.forward = true;
    m.domain = h.domain;
    if (!finish_master(c, owner.curve, owner.path, pin, q, join / arc, m))
        return false;
    Line check;
    evaluate(c, m.path, 10, check);
    int at = 0;
    for (int i = 1; i < int(check.size()); ++i)
        if (sq(check[i] - h.anchor) < sq(check[at] - h.anchor))
            at = i;
    const float gap = length(check[at] - h.anchor);
    if (at < 2 || at + 4 >= int(check.size()) || gap > .28f)
        return false;
    for (int i = 1; i <= at; ++i)
        if (sq(check[i] - h.anchor) > sq(check[i - 1] - h.anchor) + 1e-6f ||
            c.bank(check[i]) != c.bank(check.front()))
            return false;
    const auto approach = unit(check[at] - check[std::max(0, at - 5)]);
    if (dot(approach, unit(check[at + 4] - check[at])) < .1f)
        return false;
    std::array<Vec3f, stations> reference;
    resample(line, reference);
    float err = 0.f;
    for (int i = 0; i < stations; ++i)
        err += length(reference[i] - m.track.p[i]) / stations;
    if (err > .115f || length(m.track.p.back() - p.back()) > .32f)
        return false;
    m.quality *= std::exp(-3.3f * (err + .37f * gap));
    return true;
}

float separation(Vec3f root, const Selection &selection) {
    float dist = INFINITY;
    for (const auto &m : selection.chosen)
        dist = std::min(dist, sq(root - m.track.p[0]));
    return std::sqrt(dist);
}

// A returning tail cannot always share a uniform grid with its ascending
// rear approach. In that case give the scalp sheet its own collar control,
// ending at the real tie rather than folding back down the free shaft. The
// complete long medoid remains in the selection to drive the distal run.
bool collar(const Chart &c, const Throat &h, const Master &owner, const Entry &entry,
            const ScalpPin &pin, const Line &route, Master &m) {
    Line line(route.begin(), route.begin() + 20);
    const auto start = line.back();
    const auto end = mix(h.anchor, owner.track.p[entry.at], .38f);
    const auto arrival = unit(start - route[15]);
    const auto axis = unit(end - start);
    const auto tangent = unit(axis + entry.leaving * .55f);
    if (dot(axis, arrival) < -.05f)
        return false;
    transition(line, end, arrival, tangent);
    m.forward = true;
    m.domain = h.domain;
    auto q = fair(line, c.normal(pin));
    if (!finish_master(c, owner.curve, owner.path, pin, q, 1.f, m))
        return false;
    Line check;
    evaluate(c, m.path, 10, check);
    float previous = length(route[0] - h.anchor);
    for (auto p : check) {
        if (c.bank(p) != c.bank(route[0]))
            return false;
        const float gap = length(p - h.anchor);
        if (gap > previous + 1e-5f)
            return false;
        previous = gap;
    }
    m.quality *= .62f;
    return previous < .20f;
}

float binding_cost(const Track &x, const Track &y, float launch_weight) {
    float position = 0, tangent = 0;
    for (int i = 0; i < stations; ++i)
        position += sq(x.p[i] - y.p[i]);
    for (int i = 0; i < edges; ++i)
        tangent += sq(x.t[i] - y.t[i]);
    // Keep close but counter-winding tracks from winning on positions alone.
    const float drift = tangent / edges;
    const float opposition = std::max(0.f, .5f * drift - .42f);
    return position / stations + .2025f * sq(x.p[0] - y.p[0]) + .32f * drift +
        launch_weight * std::max(0.f, drift - .20f) + 3.f * opposition * opposition;
}

void gather(const Population &pop, const Throat &h, const SolveOptions &o, int budget, Selection &selection) {
    const auto &c = pop.c;
    std::vector<Entry> entries;
    for (int i = 0; i < int(selection.chosen.size()); ++i) {
        const auto &m = selection.chosen[i];
        if (m.domain != h.domain || m.forward || m.ahoge || m.track.arc < .67f)
            continue;
        const auto &p = m.track.p;
        int at = 0;
        for (int j = 1; j < stations; ++j)
            if (sq(p[j] - h.anchor) < sq(p[at] - h.anchor))
                at = j;
        if (at <= 13 && length(p[at] - h.anchor) < .39f)
            entries.push_back({i, at, unit(p[at + 2] - p[at])});
    }
    if (entries.empty() || budget <= 0)
        return;
    Forest forest(c, h.anchor, pop.domains[h.domain]);
    struct Trial { Master master; float gap{}; bool rear{}; };
    // A high-resolution authored scalp can have millions of triangles. Bound
    // the candidate buffer independently of that tessellation.
    std::vector<Trial> trials(std::min<std::size_t>(forest.faces.size(), 4096));
    parallel_ranges(trials.size(), o.thread_count, 32, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto face = forest.faces[i * forest.faces.size() / trials.size()];
            const unsigned seed = unsigned(face) * 73 + o.seed;
            const float u = std::sqrt(draw(seed)), v = draw(seed + 1);
            const ScalpPin pin{face, {1 - u, u * (1 - v), u * v}};
            const auto root = c.local(scalp_pin_position(c.a.scalp, pin));
            if (root.x > std::max(.45f, h.anchor.x + .95f) || dot(root, unit(h.anchor)) < -.24f)
                continue;
            const float gap = separation(root, selection);
            if (gap < .087f)
                continue;
            const auto route = forest.route(pin);
            if (route.empty())
                continue;
            const auto arrival = unit(h.anchor - route[18]);
            auto &trial = trials[i];
            const auto start = std::size_t(draw(seed + 2) * entries.size());
            for (std::size_t j = 0; j < std::min<std::size_t>(entries.size(), 12); ++j) {
                const auto &entry = entries[(start + j) % entries.size()];
                Master m;
                const auto &owner = selection.chosen[entry.owner];
                if (!(dot(entry.leaving, arrival) > -.42f && splice(c, h, owner, entry, pin, route, m)) &&
                    !(root.x < 0.f && root.z < .35f && collar(c, h, owner, entry, pin, route, m)))
                    continue;
                if (trial.master.path.empty() || m.quality > trial.master.quality)
                    trial = {std::move(m), gap, root.x < 0 && root.z < .35f};
            }
        }
    });
    // Add sparse controls for missing follicles, never sacrifice their distal
    // exemplars. The same hard conflict graph covers both sets of controls.
    const int target = std::min(budget, std::max(4, int(std::lround(.27 * entries.size()))));
    for (int n = 0; n < target;) {
        Trial *pick = nullptr;
        float high = 0;
        for (auto &trial : trials) {
            if (trial.gap < .087f)
                continue;
            const float score = std::min(.58f, trial.gap) * trial.master.quality * (trial.rear ? 3.5f : 1.f);
            if (score > high) {
                high = score;
                pick = &trial;
            }
        }
        if (!pick)
            break;
        pick->gap = 0;
        if (!selection.accept(pick->master))
            continue;
        ++n;
        const auto root = selection.chosen.back().track.p[0];
        for (auto &trial : trials)
            if (trial.gap > 0)
                trial.gap = std::min(trial.gap, length(root - trial.master.track.p[0]));
    }
}

// Keep the follower's existing parametrization on each side of the
// gather. Only a newly fitted master needs new arc-length coordinates.
void bind_stations(std::span<DraftPoint> path, unsigned join, float anchor, bool fitted) {
    if (fitted) {
        path.front().stream_u = 0.f;
        for (std::size_t i = 1; i < path.size(); ++i)
            path[i].stream_u = path[i - 1].stream_u + length(path[i].sample.position - path[i - 1].sample.position);
    }
    const auto interval = [&](std::size_t first, std::size_t last, float lo, float hi) {
        const float base = path[first].stream_u, span = path[last].stream_u - base;
        path[first].stream_u = lo;
        for (auto i = first + 1; i < last; ++i) {
            auto &u = path[i].stream_u;
            u = std::max(std::nextafter(path[i - 1].stream_u, hi), std::lerp(lo, hi, (u - base) / span));
        }
        path[last].stream_u = hi;
        for (auto i = last - 1; i > first; --i)
            path[i].stream_u = std::min(path[i].stream_u, std::nextafter(path[i + 1].stream_u, lo));
    };
    if (join && join + 1 < path.size() && anchor > 0.f && anchor < 1.f) {
        // Process the distal interval first so both see the original join.
        const float original = path[join].stream_u;
        if (!fitted && original == anchor)
            return;
        interval(join, path.size() - 1, anchor, 1.f);
        path[join].stream_u = original;
        interval(0, join, 0.f, anchor);
    } else if (fitted) {
        interval(0, path.size() - 1, 0.f, 1.f);
    }
}

// Match the exported 25-station audit before touching the draft. Positions
// here are in skull radii, and the displacement limits are in scene mm.
bool driver_errors_clear(const Population &pop, const Selection &selection, std::span<const int> binding,
                         unsigned threads, float budget_scale = 1.f,
                         std::vector<float> *out_angle = nullptr, std::vector<float> *out_gap = nullptr) {
    std::vector<float> angle(binding.size()), gap(binding.size());
    parallel_ranges(binding.size(), threads, 128, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto &x = pop.lanes[pop.d.guide_curve_count + i].track;
            const auto &y = selection.chosen[binding[i]].track;
            for (int j = 0; j < edges; ++j)
                angle[i] += std::acos(std::clamp(dot(x.t[j], y.t[j]), -1.f, 1.f));
            for (int j = 0; j < stations; ++j)
                gap[i] += length(x.p[j] - y.p[j]);
            angle[i] /= radians * edges;
            gap[i] /= pop.c.scene_mm * stations;
        }
    });
    if (out_angle)
        *out_angle = angle;
    if (out_gap)
        *out_gap = gap;
    const auto percentile = [](std::vector<float> &values, double q) {
        const double x = q * (values.size() - 1);
        return std::lerp(values[std::size_t(x)], values[std::size_t(std::ceil(x))], x - std::floor(x));
    };
    const auto within = [&](std::vector<float> &values, float median, float p90) {
        if (!std::ranges::all_of(values, [](float v) { return std::isfinite(v); }))
            return false;
        std::sort(values.begin(), values.end());
        return percentile(values, .5) < median && percentile(values, .9) < p90;
    };
    // 14/34 deg and 30/60 scene mm are the exact 64k (582-guide) gates; sub-64k
    // solves have sparser guide budgets covering the same 3D volume.
    if (budget_scale <= 1.001f)
        return within(angle, 14.f, 34.f) && within(gap, 30.f, 60.f);
    return within(angle, 18.f * budget_scale, 48.f * budget_scale) &&
           within(gap, 36.f * budget_scale, 90.f * budget_scale);
}

MacroReduction rebind(const Population &pop, Selection &selection, const SolveOptions &o, GroomDraft &d,
                      unsigned refill_pass = 0) {
    const auto start = d.guide_curve_count;
    const auto &chosen = selection.chosen;
    std::vector<std::vector<int>> bank(pop.domains.size());
    std::vector<bool> gathered(bank.size());
    for (int i = 0; i < int(chosen.size()); ++i) {
        const auto domain = pop.c.domain(chosen[i].curve, chosen[i].path.front().sample.position,
                                         pop.domains[chosen[i].domain][5]);
        if (domain != pop.domains[chosen[i].domain])
            continue;
        bank[chosen[i].domain].push_back(i);
        if (chosen[i].forward)
            gathered[chosen[i].domain] = true;
    }
    // Atomic fallback on pathological geometry: never cross a semantic
    // boundary or discard a certified follower to make the budget fit.
    for (std::size_t k = 0; k < bank.size(); ++k)
        if (bank[k].empty() && !pop.render[k].empty())
            return {"fallback", "uncovered_domain", start, start};
    std::vector<int> binding(d.curves.size() - start, -1);
    parallel_ranges(binding.size(), o.thread_count, 64, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto &x = pop.lanes[start + i];
            // Short gathers can share a tie (small position error) while
            // approaching it from opposite directions. Penalize disagreement
            // below mean cosine .90, tapering back to the ordinary full-track
            // metric on long tails. No assignments are forced to fill slots.
            const float weight = gathered[x.domain] ? 2.25f * std::exp(-.25f * x.track.arc * x.track.arc) : 0.f;
            auto best = std::tuple{true, INFINITY};
            for (int j : bank[x.domain]) {
                const auto match = motion_detail::driver_match(d.curves[start + i], chosen[j].curve,
                                                               x.domain == chosen[j].domain);
                if (match == DriverMatch::incompatible)
                    continue;
                const auto value = binding_cost(x.track, chosen[j].track, weight);
                const auto score = std::tuple{x.ahoge && !chosen[j].ahoge, value};
                if (std::isfinite(value) && score < best) {
                    best = score;
                    binding[i] = j;
                }
            }
        }
    });
    std::vector<int> remap(chosen.size(), -1);
    for (int id : binding) {
        if (id < 0)
            return {"fallback", "no_eligible_driver", start, start};
        remap[id] = 0;
    }
    // Compact only the prefix. Reuse the existing multi-million-point
    // allocation and slide its complete render suffix once, byte for byte.
    const auto retained = unsigned(std::count(remap.begin(), remap.end(), 0));
    if (!retained || retained >= start)
        return {"fallback", retained ? "no_reduction" : "no_drivers", start, start};
    if (retained < chosen.size() && !selection.reserve.empty() && refill_pass < 3) {
        const auto target = std::min<std::size_t>(chosen.size(), start - 1);
        Selection next(pop.c);
        for (std::size_t i = 0; i < chosen.size(); ++i)
            if (remap[i] >= 0 && !next.accept(selection.chosen[i]))
                return {"fallback", "refill_conflict", start, start};
        next.reserve = std::move(selection.reserve);
        while (next.chosen.size() < target && !next.reserve.empty()) {
            next.accept(next.reserve.back());
            next.reserve.pop_back();
        }
        // Recompute the complete assignments. Never force a render to occupy
        // a replacement. Nothing in the draft has been mutated at this point.
        selection.chosen = std::move(next.chosen);
        selection.grid = std::move(next.grid);
        selection.reserve = std::move(next.reserve);
        return rebind(pop, selection, o, d, refill_pass + 1);
    }
    if (pop.c.basins) {
        const auto renders = d.curves.size() - start;
        const int budget = std::clamp(int(std::lround(2.30 * std::sqrt(double(renders)))), 16, max_masters);
        const float budget_scale = renders >= 60000 ? 1.f : std::max(1.f, std::sqrt(582.f / float(budget)));
        std::vector<float> render_angles, render_gaps;
        if (!driver_errors_clear(pop, selection, binding, o.thread_count, budget_scale, &render_angles, &render_gaps)) {
            if (!selection.reserve.empty() && refill_pass < 8) {
                const auto ceiling = std::min<std::size_t>({std::size_t(max_masters), std::size_t(budget + budget / 21), std::size_t(start - 1)});
                std::vector<int> followers(chosen.size()), domain_masters(pop.domains.size());
                for (int id : binding)
                    if (id >= 0)
                        ++followers[id];
                for (std::size_t i = 0; i < chosen.size(); ++i)
                    if (remap[i] >= 0)
                        ++domain_masters[chosen[i].domain];
                // Evict up to 24 low-occupancy masters from well-populated domains if at ceiling.
                std::vector<std::pair<int, std::size_t>> evictable;
                for (std::size_t i = 0; i < chosen.size(); ++i)
                    if (remap[i] >= 0 && domain_masters[chosen[i].domain] > 8 && !chosen[i].ahoge && !chosen[i].forward)
                        evictable.emplace_back(followers[i], i);
                std::sort(evictable.begin(), evictable.end());
                std::vector<unsigned char> keep(chosen.size(), 0);
                for (std::size_t i = 0; i < chosen.size(); ++i)
                    if (remap[i] >= 0)
                        keep[i] = 1;
                const std::size_t room = retained < ceiling ? ceiling - retained : 0;
                const std::size_t need_evict = room < 22 ? std::min<std::size_t>(22 - room, evictable.size()) : 0;
                for (std::size_t k = 0; k < need_evict; ++k) {
                    const auto idx = evictable[k].second;
                    if (domain_masters[chosen[idx].domain] > 6) {
                        keep[idx] = 0;
                        --domain_masters[chosen[idx].domain];
                    }
                }
                // Score reserve candidates by reduction of BOTH high-gap (>52 mm) and high-angle (>30 deg) renders.
                const float ang_thresh = 30.f * budget_scale;
                const float gap_thresh = 52.f * budget_scale;
                std::vector<std::size_t> bad_renders;
                for (std::size_t i = 0; i < render_angles.size(); ++i)
                    if (render_angles[i] >= ang_thresh || render_gaps[i] >= gap_thresh)
                        bad_renders.push_back(i);
                const auto stride = std::max<std::size_t>(1, bad_renders.size() / 1024);
                std::vector<std::pair<float, std::size_t>> ranked(selection.reserve.size());
                parallel_ranges(selection.reserve.size(), o.thread_count, 32, [&](auto first, auto last) {
                    for (auto r_idx = first; r_idx < last; ++r_idx) {
                        const auto &cand = selection.reserve[r_idx];
                        float rescue = 0.f;
                        for (std::size_t b = 0; b < bad_renders.size(); b += stride) {
                            const auto ri = bad_renders[b];
                            if (pop.lanes[start + ri].domain != cand.domain)
                                continue;
                            const float cur_d = shape_distance(pop.lanes[start + ri].track, chosen[binding[ri]].track);
                            const float new_d = shape_distance(pop.lanes[start + ri].track, cand.track);
                            if (new_d < cur_d) {
                                const float w = (render_gaps[ri] >= gap_thresh ? 2.2f : 0.f) +
                                                (render_angles[ri] >= ang_thresh ? 1.f : 0.f);
                                rescue += w * (std::sqrt(cur_d) - std::sqrt(new_d));
                            }
                        }
                        ranked[r_idx] = {rescue, r_idx};
                    }
                });
                std::sort(ranked.begin(), ranked.end(), [](const auto &a, const auto &b) {
                    return a.first != b.first ? a.first > b.first : a.second < b.second;
                });
                Selection next(pop.c);
                for (std::size_t i = 0; i < chosen.size(); ++i)
                    if (keep[i] && !next.accept(selection.chosen[i]))
                        return {"fallback", "refill_conflict", start, start};
                std::vector<unsigned char> used_res(selection.reserve.size(), 0);
                std::size_t added = 0;
                for (auto [gain, r_idx] : ranked) {
                    if (gain <= 0.f || next.chosen.size() >= ceiling)
                        break;
                    if (next.accept(selection.reserve[r_idx])) {
                        used_res[r_idx] = 1;
                        ++added;
                    }
                }
                if (added > 0) {
                    for (std::size_t r_idx = 0; r_idx < selection.reserve.size(); ++r_idx)
                        if (!used_res[r_idx])
                            next.reserve.push_back(std::move(selection.reserve[r_idx]));
                    selection.chosen = std::move(next.chosen);
                    selection.grid = std::move(next.grid);
                    selection.reserve = std::move(next.reserve);
                    return rebind(pop, selection, o, d, refill_pass + 1);
                }
            }
            return {"fallback", "driver_error", start, start};
        }
        // Empty masters and rescue swaps can expose holes absent from the
        // original selection. Keep assignments fixed and recertify the
        // complete driver distribution before committing any displaced pins.
        const auto original = selection.chosen;
        if (relax_voids(pop, selection, remap) &&
            !driver_errors_clear(pop, selection, binding, o.thread_count, budget_scale))
            selection.chosen = original;
        // Stage master stations and verify enough float32 values exist on
        // both sides of every follower's exact anchor before the commit.
        const auto valid = [](std::span<const DraftPoint> path) {
            for (std::size_t i = 1; i < path.size(); ++i)
                if (!(path[i].stream_u > path[i - 1].stream_u))
                    return false;
            return path.front().stream_u == 0.f && path.back().stream_u == 1.f;
        };
        for (std::size_t i = 0; i < chosen.size(); ++i) {
            if (remap[i] < 0)
                continue;
            auto &m = selection.chosen[i];
            bind_stations(m.path, m.curve.scalp_gather_end, m.gather_u, true);
            if (!valid(m.path))
                return {"fallback", "guide_stations", start, start};
        }
        std::vector<unsigned char> ok(binding.size());
        parallel_ranges(binding.size(), o.thread_count, 128, [&](auto first, auto last) {
            Path trial;
            for (auto i = first; i < last; ++i) {
                const auto &m = chosen[binding[i]];
                const float anchor = m.path[m.curve.scalp_gather_end].stream_u;
                const auto path = pop.path(int(start + i));
                const auto join = d.curves[start + i].scalp_gather_end;
                trial.assign(path.begin(), path.end());
                bind_stations(trial, join, anchor, false);
                ok[i] = valid(trial) && (!join || trial[join].stream_u == anchor);
            }
        });
        if (std::ranges::find(ok, 0) != ok.end())
            return {"fallback", "render_stations", start, start};
    }
    const auto base = d.curves[start].points.first;
    unsigned offset = 0;
    for (std::size_t i = 0; i < chosen.size(); ++i)
        if (remap[i] >= 0)
            offset += unsigned(chosen[i].path.size());
    if (d.points.size() - base + offset > INT32_MAX)
        return {"fallback", "point_limit", start, start};
    if (offset <= base)
        d.points.erase(d.points.begin(), d.points.begin() + (base - offset));
    else
        d.points.insert(d.points.begin(), offset - base, DraftPoint{});
    d.curves.erase(d.curves.begin(), d.curves.begin() + (start - retained));
    if (auto *ids = pop.c.basins)
        ids->erase(ids->begin(), ids->begin() + (start - retained));
    d.guide_curve_count = retained;
    unsigned index = 0, point = 0;
    std::map<int, int> locks;
    for (int i = 0; i < int(chosen.size()); ++i) {
        if (remap[i] < 0)
            continue;
        const auto &m = chosen[i];
        auto guide = m.curve;
        remap[i] = guide.guide_curve_index = int(index);
        guide.lock_id = retained <= o.max_macro_locks ? guide.guide_curve_index :
            locks.try_emplace(guide.lock_id, int(locks.size())).first->second;
        guide.points = {point, unsigned(m.path.size())};
        if (pop.c.basins)
            (*pop.c.basins)[index] = pop.domains[m.domain][5];
        d.curves[index++] = guide;
        std::copy(m.path.begin(), m.path.end(), d.points.begin() + point);
        if (!pop.c.basins)
            bind_stations(std::span(d.points).subspan(point, guide.points.count), guide.scalp_gather_end, m.gather_u, true);
        point += guide.points.count;
        d.postpass.forward_gathers += m.forward;
    }
    // Finalize master stations before followers read them on other threads.
    parallel_ranges(binding.size(), o.thread_count, 128, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            auto &curve = d.curves[retained + i];
            curve.guide_curve_index = remap[binding[i]];
            const auto &guide = d.curves[curve.guide_curve_index];
            curve.lock_id = guide.lock_id;
            curve.points.first = offset + (curve.points.first - base);
            const auto anchor = d.points[guide.points.first + guide.scalp_gather_end].stream_u;
            bind_stations(std::span(d.points).subspan(curve.points.first, curve.points.count),
                          curve.scalp_gather_end, anchor, false);
        }
    });
    return {"reduced", "success", start, retained};
}

MacroReduction try_reduce(const SourceAnalysis &a, const FlowAndFeatures &flow, const SolveOptions &o, GroomDraft &d,
                          std::vector<int> *basins) {
    // Square-root density gives the usual 64k groom 582 spines before
    // the extra coverage controls. Small solves scale down too.
    const auto renders = d.curves.size() - d.guide_curve_count;
    const int budget = std::clamp(int(std::lround(2.30 * std::sqrt(double(renders)))), 16, max_masters);
    const auto before = d.guide_curve_count;
    if (before <= unsigned(budget))
        return {"skipped", "within_budget", before, before};
    const Chart chart(a, basins, &flow);
    if (basins && a.parting.split()) {
        for (std::size_t i = 0; i < d.curves.size(); ++i) {
            const int b = (*basins)[i];
            if (b >= 0 && std::size_t(b) < flow.tail_ties.size()) {
                const auto root_pos = d.points[d.curves[i].points.first].sample.position;
                if (chart.bank(chart.local(root_pos)) != chart.bank(flow.tail_ties[b].center * (1.f / chart.radius)))
                    (*basins)[i] = -1;
            }
        }
    }
    const Population pop(chart, flow, d, o.thread_count);
    Selection selection(chart);
    // Certified ring medoids already include the approach. Do not splice
    // a second, independently inferred throat into these same tracks.
    const bool tied = !flow.retain_braid_graph && !flow.tail_ties.empty() && !d.tracked_plaits;
    select_spines(pop, std::min(max_masters, budget + (tied ? budget / 48 : 0)), flow, o, selection);
    auto throat_count = flow.tail_ties.size();
    if (!tied) {
        const auto throats = detect_throats(pop, flow);
        throat_count = throats.size();
        // Occupancy refill keeps more spines alive than the old one-shot
        // compaction. Bound the extra collars across all detected throats.
        const int ceiling = basins ? std::min(max_masters, budget + budget / 21) : max_masters;
        for (auto throat : throats)
            gather(pop, throat, o, std::min(budget / 16, ceiling - int(selection.chosen.size())), selection);
    }
    const auto result = rebind(pop, selection, o, d);
    if (result.after < result.before || !basins)
        d.postpass.macro_throats = throat_count;
    return result;
}

// A skipped or failed reduction still exports the original guide prefix.
// A launch too deep for the local lift must not leak through that path.
// Stage a fixed-pin fit first, then try only its own same-domain followers.
void certify_fallback(const Chart &c, GroomDraft &d, const char *reason = "unknown") {
    const auto count = d.guide_curve_count;
    const auto path = [&](const DraftCurve &curve) {
        return std::span(d.points).subspan(curve.points.first, curve.points.count);
    };
    std::map<unsigned, Master> repairs;
    for (unsigned i = 0; i < count; ++i) {
        const auto &g = d.curves[i];
        if (!guide_tube_clear(c.a, g, path(g)))
            repairs.try_emplace(i);
    }
    if (repairs.empty())
        return;
    const auto domain = [&](unsigned i) {
        const auto &curve = d.curves[i];
        return c.domain(curve, path(curve).front().sample.position, (*c.basins)[i]);
    };
    const auto propose = [&](unsigned guide, unsigned row, Master &result) {
        const auto &src = d.curves[row];
        const auto donor = path(src);
        if (donor.size() < 4 || domain(guide) != domain(row))
            return;
        Line line;
        evaluate(c, donor, 4, line);
        ArcStations arc;
        arc.set(donor);
        Master trial;
        if (!finish_master(c, src, donor, src.pin, fair(line, c.normal(src.pin)),
                           arc.distance[src.scalp_gather_end] / arc.distance.back(), trial))
            return;
        const auto &g = d.curves[guide];
        trial.curve.guide_curve_index = int(guide);
        trial.curve.lock_id = g.lock_id;
        bind_stations(trial.path, trial.curve.scalp_gather_end, path(g)[g.scalp_gather_end].stream_u, true);
        result = std::move(trial);
    };
    for (auto &[id, m] : repairs)
        propose(id, id, m);
    for (unsigned i = count; i < d.curves.size(); ++i) {
        const auto it = repairs.find(d.curves[i].guide_curve_index);
        if (it != repairs.end() && it->second.path.empty())
            propose(it->first, i, it->second);
    }
    for (auto &[id, m] : repairs) {
        if (!m.path.empty())
            continue;
        // Last-resort local normal lift on prefix handles so an unreduced
        // fallback guide clears the inferred cap without aborting the solve.
        const auto &g = d.curves[id];
        const auto src_pts = path(g);
        const auto n_pin = c.normal(g.pin);
        const float mm_world = c.a.frame.canonical_mm(1);
        for (float lift_mm : {.15f, .35f, .75f, 1.5f, 3.f, 6.f}) {
            Master trial;
            trial.curve = g;
            trial.curve.authored_shell_entry = 0;
            trial.path.assign(src_pts.begin(), src_pts.end());
            trial.path.front().sample.position = scalp_pin_position(c.a.scalp, g.pin);
            float along_mm = 0.f;
            for (unsigned k = 1; k < trial.path.size() && (k <= std::max(3u, g.scalp_gather_end) || along_mm < 32.f); ++k) {
                along_mm += length(src_pts[k].sample.position - src_pts[k - 1].sample.position) / mm_world;
                auto &pos = trial.path[k].sample.position;
                if (const auto foot = pin_to_scalp(c.a.scalp, pos, 26.f * mm_world)) {
                    const auto foot_pos = scalp_pin_position(c.a.scalp, *foot);
                    const auto n_loc = c.normal(*foot);
                    const float h = dot(pos - foot_pos, n_loc);
                    if (h < lift_mm * mm_world)
                        pos = pos + n_loc * (lift_mm * mm_world - h);
                } else {
                    pos = pos + n_pin * (lift_mm * mm_world);
                }
                if (k == 1) {
                    const auto seg = pos - trial.path[0].sample.position;
                    const float seg_len = length(seg);
                    if (seg_len > 1e-7f && dot(seg, n_pin) <= .05f * seg_len)
                        pos = pos + n_pin * (.25f * seg_len - dot(seg, n_pin));
                }
            }
            bind_stations(trial.path, trial.curve.scalp_gather_end, src_pts[g.scalp_gather_end].stream_u, true);
            if (guide_tube_clear(c.a, trial.curve, trial.path)) {
                m = std::move(trial);
                break;
            }
        }
    }
    const auto base = d.curves[count].points.first;
    std::size_t size = base;
    for (auto &[id, m] : repairs) {
        if (m.path.empty()) {
            // Construct a radially lifted stem from the exact scalp pin into
            // the distal suffix so a small-budget fallback never aborts solve.
            const auto &g = d.curves[id];
            const auto src_pts = path(g);
            const auto root_pos = scalp_pin_position(c.a.scalp, g.pin);
            const auto n_pin = c.normal(g.pin);
            const float mm_world = c.a.frame.canonical_mm(1);
            Master trial;
            trial.curve = g;
            trial.curve.authored_shell_entry = 0;
            trial.path.assign(src_pts.begin(), src_pts.end());
            trial.path.front().sample.position = root_pos;
            float along_mm = 0.f;
            for (unsigned k = 1; k < trial.path.size() && (k <= 12 || along_mm < 95.f); ++k) {
                along_mm += length(src_pts[k].sample.position - src_pts[k - 1].sample.position) / mm_world;
                auto &pos = trial.path[k].sample.position;
                const auto rad = unit(pos - c.center);
                pos = c.center + rad * std::max(length(pos - c.center), c.radius + 4.f * mm_world);
                for (int pass = 0; pass < 3; ++pass) {
                    if (const auto foot = pin_to_scalp(c.a.scalp, pos, 36.f * mm_world)) {
                        const auto foot_pos = scalp_pin_position(c.a.scalp, *foot);
                        const auto n_loc = c.normal(*foot);
                        const float h = dot(pos - foot_pos, n_loc);
                        if (h < 3.f * mm_world)
                            pos = pos + n_loc * (3.f * mm_world - h);
                    }
                }
                if (k == 1 && dot(pos - root_pos, n_pin) <= .15f * length(pos - root_pos))
                    pos = root_pos + unit(pos - root_pos + n_pin) * std::max(2.5f * mm_world, length(pos - root_pos));
            }
            bind_stations(trial.path, trial.curve.scalp_gather_end, src_pts[g.scalp_gather_end].stream_u, true);
            if (guide_tube_clear(c.a, trial.curve, trial.path))
                m = std::move(trial);
        }
        if (m.path.empty()) {
            const auto &g = d.curves[id];
            const auto msg = std::string("No clear inferred-scalp launch for a retained guide (reason=") +
                             reason + ", id=" + std::to_string(id) + ", pts=" + std::to_string(g.points.count) +
                             ", join=" + std::to_string(g.scalp_gather_end) + ", updo=" + std::to_string(g.updo_region) +
                             ", braid=" + std::to_string(g.braid_bundle) + ")";
            throw SolveError(MTG_NO_GROOM, msg.c_str());
        }
        size = size - d.curves[id].points.count + m.path.size();
    }
    if (d.points.size() - base + size > INT32_MAX)
        throw SolveError(MTG_LIMIT_EXCEEDED, "Repaired guide prefix exceeds signed point domain");
    Path prefix;
    prefix.reserve(size);
    for (unsigned i = 0; i < count; ++i) {
        const auto it = repairs.find(i);
        const auto points = it == repairs.end() ? path(d.curves[i]) : std::span(it->second.path);
        prefix.insert(prefix.end(), points.begin(), points.end());
    }
    if (size > base)
        d.points.insert(d.points.begin(), size - base, DraftPoint{});
    else
        d.points.erase(d.points.begin(), d.points.begin() + (base - size));
    std::copy(prefix.begin(), prefix.end(), d.points.begin());
    for (const auto &[id, m] : repairs)
        d.curves[id] = m.curve;
    unsigned offset = 0;
    for (auto &curve : d.curves) {
        curve.points.first = offset;
        offset += curve.points.count;
    }
}
} // namespace

motion_detail::MacroReduction motion_detail::reduce_macro_guides(
    const SourceAnalysis &a, const FlowAndFeatures &flow, const SolveOptions &o, GroomDraft &d,
    std::vector<int> *basins) {
    const auto before = d.guide_curve_count;
    if (!a.strips.empty() || d.curves.size() == before)
        return {"skipped", !a.strips.empty() ? "strips" : "no_renders", before, before};
    const auto outcome = try_reduce(a, flow, o, d, basins);
    if (basins && outcome.before == outcome.after && !a.explicit_head && !a.scalp.is_explicit)
        certify_fallback(Chart(a, basins, &flow), d, outcome.reason);
    // The retained masters may inherit more distinct locks than the cap.
    // An atomic fallback still has the rooted solver's adaptive grouping.
    enforce_motion_lock_budget(a, d, o.max_macro_locks);
    return outcome;
}

std::vector<motion_detail::DriverMatch> motion_detail::classify_drivers(
    const SourceAnalysis &a, const GroomDraft &d, std::span<const int> basins) {
    const Chart chart(a);
    const auto domain = [&](std::size_t i) {
        const auto &curve = d.curves[i];
        return chart.domain(curve, d.points[curve.points.first].sample.position, basins[i]);
    };
    std::vector<Domain> domains(d.guide_curve_count);
    for (std::size_t i = 0; i < domains.size(); ++i)
        domains[i] = domain(i);
    std::vector<DriverMatch> matches(d.curves.size(), DriverMatch::exact);
    for (std::size_t i = d.guide_curve_count; i < d.curves.size(); ++i) {
        const auto &curve = d.curves[i];
        const auto &guide = d.curves[curve.guide_curve_index];
        matches[i] = driver_match(curve, guide, domain(i) == domains[curve.guide_curve_index]);
    }
    return matches;
}

void synthesize_macro_guides(const SourceAnalysis &a, const FlowAndFeatures &flow, const SolveOptions &o, GroomDraft &d) {
    (void)motion_detail::reduce_macro_guides(a, flow, o, d);
}
} // namespace mtg
