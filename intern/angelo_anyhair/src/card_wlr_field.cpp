#include "card_wlr.hpp"
#if defined(MTG_BUILD_CARDS_V2)
#include <deque>
#include <fstream>
#include <iomanip>
#include <locale>
#include <map>
#include <queue>
#include <set>
#include <tuple>

namespace mtg::wlr {
using namespace structural_math;

std::uint64_t mesh_key(const SourceAnalysis &s) {
    std::uint64_t h = 14695981039346656037ull;
    auto mix = [&](auto v) {
        for (auto byte : std::bit_cast<std::array<unsigned char, sizeof(v)>>(v))
            h = (h ^ byte) * 1099511628211ull;
    };
    const auto &f = s.frame;
    mix(f.front_axis);
    mix(f.world_units_per_canonical_unit);
    mix(f.origin_world.x);
    mix(f.origin_world.y);
    mix(f.origin_world.z);
    mix(s.cranial.skull_radius);
    for (auto p : s.mesh.vertices) {
        mix(p.x);
        mix(p.y);
        mix(p.z);
    }
    for (auto t : s.mesh.triangles)
        for (auto v : t)
            mix(v);
    for (auto v : s.topology.welded_vertex)
        mix(v);
    return h;
}

namespace {
using Key = std::array<int, 2>;
float sat(float x) {
    return std::clamp(x, 0.f, 1.f);
}
Vec3f plane(Vec3f v, Vec3f n) {
    return v - n * dot(v, n);
}
Key edge_key(const SourceAnalysis &s, int e) {
    const auto t = s.mesh.triangles[e / 3];
    const auto &w = s.topology.welded_vertex;
    int a = w[t[(e + 1) % 3]], b = w[t[(e + 2) % 3]];
    return {std::min(a, b), std::max(a, b)};
}
struct Priors {
    std::span<const NeuralFace> faces;
    std::map<Key, const NeuralPair *> pairs;
    std::map<Key, const NeuralEdge *> edges;
    Priors(const SourceAnalysis &s, const WlrNeuralPrior *p) {
        if (!p)
            return;
        auto require = [](bool ok) {
            if (!ok)
                throw std::invalid_argument("Misaligned or invalid WLR prior");
        };
        require(p->mesh_key == mesh_key(s) && p->faces.size() == s.faces.size());
        auto check = [&](const auto &v, float lo = 0, float hi = 1) {
            for (std::size_t i = 0; i < v.value.size(); ++i)
                require(v.confidence[i] >= 0 && v.confidence[i] <= 1 && v.value[i] >= lo && v.value[i] <= hi);
        };
        faces = p->faces;
        for (const auto &f : faces) {
            check(f.flow, -1);
            check(f.polarity);
            check(f.crest_offset, -16, 16);
            check(f.crest);
            check(f.lateral, -1);
            check(f.progress);
            check(f.section, -1, 16);
            check(f.events);
            for (int i = 0; i < 4; ++i)
                require(f.section.value[i] >= 0);
            require(f.section.value[4] <= 1);
        }
        std::set<Key> valid;
        if (!p->edges.empty())
            for (int e = 0; e < int(s.topology.twin.size()); ++e)
                valid.insert(edge_key(s, e));
        for (const auto &e : p->edges) {
            check(e.evidence);
            require(valid.contains(e.welded) && edges.emplace(e.welded, &e).second);
        }
        for (const auto &r : p->pairs) {
            check(r.continuation);
            check(r.depth_order);
            require(r.from >= 0 && r.to >= 0 && r.from < int(faces.size()) && r.to < int(faces.size()) &&
                    r.from != r.to && pairs.emplace(Key{r.from, r.to}, &r).second);
        }
    }
};

// Fit in units of the probe radius. Singular or one-sided stencils carry no vote.
struct Datum {
    double x[6], h, weight;
};
bool quadratic(const std::vector<Datum> &data, double (&c)[6]) {
    if (data.size() < 9)
        return false;
    for (int pass = 0; pass < 2; ++pass) {
        double m[6][7]{};
        for (const auto &p : data) {
            double err = p.h;
            for (int i = 0; i < 6; ++i)
                err -= p.x[i] * c[i];
            double w = p.weight * (pass ? .035 / std::max(.035, std::abs(err)) : 1.);
            for (int i = 0; i < 6; ++i) {
                for (int j = 0; j < 6; ++j)
                    m[i][j] += w * p.x[i] * p.x[j];
                m[i][6] += w * p.x[i] * p.h;
            }
        }
        const double floor = 1e-4 * m[0][0];
        for (int i = 0; i < 6; ++i) {
            int k = i;
            for (int j = i + 1; j < 6; ++j)
                if (std::abs(m[j][i]) > std::abs(m[k][i]))
                    k = j;
            if (std::abs(m[k][i]) <= floor)
                return false;
            if (k != i)
                std::swap(m[i], m[k]);
            for (int j = i + 1; j < 6; ++j) {
                double t = m[j][i] / m[i][i];
                for (int l = i; l <= 6; ++l)
                    m[j][l] -= t * m[i][l];
            }
        }
        for (int i = 5; i >= 0; --i) {
            double v = m[i][6];
            for (int j = i + 1; j < 6; ++j)
                v -= m[i][j] * c[j];
            c[i] = v / m[i][i];
        }
    }
    return true;
}

struct Builder {
    const StructuralAnalysis &a;
    const SourceAnalysis &s;
    const float R;
    Priors priors;
    WlrEvidenceGraph g;
    std::vector<Vec3f> flow;
    std::vector<int> seen;
    std::vector<FaceId> neighborhood;
    std::vector<Datum> data;
    std::vector<VisibleSpan> spans;
    std::vector<SculptedCardTip> tips;
    struct Claim {
        int id;
        Vec3f pos, tangent;
    };
    std::vector<std::vector<Claim>> owners;
    std::vector<float> crease;
    int token{};
    Builder(const StructuralAnalysis &analysis, const SolveOptions &options, const WlrNeuralPrior *p)
        : a(analysis), s(a.source), R(s.cranial.skull_radius), priors(s, p), flow(card_directed_field(a, options)),
          seen(s.faces.size()), owners(s.faces.size()), crease(s.topology.twin.size()) {
        g.faces.resize(s.faces.size());
        for (int i = 0; i < int(s.faces.size()); ++i) {
            if (!exterior(i))
                continue;
            auto &f = g.faces[i];
            f.center = surface_position(s, {i, {1.f / 3, 1.f / 3, 1.f / 3}});
            if (!priors.faces.empty()) {
                const auto &q = priors.faces[i];
                const auto [x, y, z] = q.flow.value;
                const Vec3f t = unit(plane({x, y, z}, s.faces[i].normal));
                const float w =
                    .5f * std::ranges::min(q.flow.confidence) * q.polarity.value[0] * q.polarity.confidence[0];
                if (dot(flow[i], t) >= 0)
                    flow[i] = unit(flow[i] + t * w);
            }
            f.tangent = flow[i];
        }
    }
    bool exterior(int i) const { return s.faces[i].classification == FaceClass::exterior; }
    void gather(int i, float radius, bool same_bank = false) {
        auto &center = g.faces[i].center;
        neighborhood.clear();
        neighborhood.push_back(i);
        seen[i] = ++token;
        for (std::size_t j = 0; j < neighborhood.size(); ++j) {
            for (int k = 0; k < 3; ++k) {
                const int e = 3 * neighborhood[j] + k, h = s.topology.twin[e];
                if (h < 0 || seen[h / 3] == token)
                    continue;
                if (same_bank && (crease[e] >= .24f || g.faces[h / 3].valley >= .24f ||
                                  (a.flow.flow[neighborhood[j]].cut_edges & (1 << k))))
                    continue;
                int f = h / 3;
                seen[f] = token;
                if (dot(s.faces[f].normal, s.faces[i].normal) > .25f && length(g.faces[f].center - center) <= radius)
                    neighborhood.push_back(f);
            }
        }
    }
    void measure(int i) {
        auto &f = g.faces[i];
        if (length(f.tangent) < .9f)
            return;
        Vec3f n = s.faces[i].normal, b = unit(cross(f.tangent, n));
        gather(i, scales.back() * R);
        float ridge = 0, valley = 0;
        unsigned positive = 0, negative = 0;
        for (int k = 0; k < 4; ++k) {
            const float r = scales[k] * R;
            data.clear();
            unsigned sides = 0;
            for (int j : neighborhood) {
                Vec3f d = (g.faces[j].center - f.center) * (1 / r);
                const float d2 = dot(d, d);
                if (d2 > 1)
                    continue;
                double x = dot(d, b), y = dot(d, f.tangent);
                sides |= (x < -.32) | ((x > .32) << 1) | ((y < -.32) << 2) | ((y > .32) << 3);
                data.push_back({{1, x, y, x * x, x * y, y * y},
                                dot(d, n),
                                std::min(1.f, s.faces[j].twice_area / (r * r * .1f)) / (1 + 3 * d2)});
            }
            double c[6]{};
            if (sides != 15 || !quadratic(data, c))
                continue;
            f.resolved |= 1u << k;
            f.k_perp[k] = float(2 * c[3]) / r;
            f.k_parallel[k] = float(2 * c[5]) / r;
            // Remove the isotropic convex component, keeping cylindrical detail.
            const float u = f.k_perp[k] * r, v = f.k_parallel[k] * r;
            const float contrast = u - std::clamp(v, -scales[k] * 1.5f, 0.f);
            float response =
                sat((std::abs(contrast) - .035f) / .46f) * std::abs(u) / (std::abs(u) + std::abs(v) + .015f);
            response *= sat(1.f - std::abs(float(c[1])) / (.04f + .75f * std::abs(u)));
            if (response < .07f)
                continue;
            if (contrast < 0) {
                negative |= 1u << k;
                ridge += response;
            } else {
                positive |= 1u << k;
                valley += response;
            }
        }
        const float q = .65f + .35f * sat(a.flow.flow[i].coherence);
        auto persistent = [&](unsigned mask, float score) {
            if (!(mask & (mask >> 1)))
                return 0.f;
            f.persistent |= mask;
            return sat(q * score / std::popcount(mask));
        };
        f.ridge = persistent(negative, ridge);
        f.valley = persistent(positive, valley);
        if (!priors.faces.empty() && f.ridge > 0) {
            const auto &p = priors.faces[i].crest;
            f.ridge = std::lerp(f.ridge, p.value[0], .3f * p.confidence[0]);
        }
    }

    // A sharp V can lack a two-sided quadratic stencil. Keep signed hinge
    // evidence separate from smooth curvature and only block the actual edge.
    void creases() {
        for (int e = 0; e < int(crease.size()); ++e) {
            int h = s.topology.twin[e];
            if (h < e)
                continue;
            const auto tri = s.mesh.triangles[e / 3];
            Vec3f edge = unit(s.mesh.vertices[tri[(e + 2) % 3]] - s.mesh.vertices[tri[(e + 1) % 3]]);
            const auto n = s.faces[e / 3].normal, m = s.faces[h / 3].normal;
            const float angle = std::atan2(-dot(cross(n, m), edge), dot(n, m));
            float align = std::max(std::abs(dot(flow[e / 3], edge)), std::abs(dot(flow[h / 3], edge)));
            crease[e] = crease[h] = sat((angle - .22f) / .85f) * sat((align - .3f) / .5f);
        }
    }
    // March to the next barycentric zero, never jump between nearby sheets.
    struct Walker {
        SurfaceRef ref;
        Vec3f dir;
    };
    bool advance(Walker &w, bool lateral, float &step, Bound &stop) {
        int i = w.ref.face;
        auto tri = s.mesh.triangles[i];
        auto &v = s.mesh.vertices;
        const Vec3f n = s.faces[i].normal;
        const auto [x, y, z] = w.ref.barycentric;
        float bary[3]{x, y, z}, deriv[3];
        step = INFINITY;
        int side = -1;
        for (int k = 0; k < 3; ++k) {
            auto edge = v[tri[(k + 2) % 3]] - v[tri[(k + 1) % 3]];
            deriv[k] = dot(cross(n, edge), w.dir) / s.faces[i].twice_area;
            if (deriv[k] < -1e-6f / R && -bary[k] / deriv[k] < step) {
                step = -bary[k] / deriv[k];
                side = k;
            }
        }
        if (side < 0 || step > .24f * R)
            return false;
        const int edge = 3 * i + side, twin = s.topology.twin[edge];
        if (twin < 0) {
            stop = Bound::rim;
            return false;
        }
        int j = twin / 3;
        if (dot(n, s.faces[j].normal) < .32f || (a.flow.flow[i].cut_edges & (1 << side)))
            return false;
        if (!priors.edges.empty()) {
            const auto it = priors.edges.find(edge_key(s, edge));
            if (it != priors.edges.end()) {
                const auto &p = it->second->evidence;
                if (p.value[2] * p.confidence[2] > .9f && dot(n, s.faces[j].normal) < .8f)
                    return false;
            }
        }
        if (crease[edge] >= .24f || g.faces[j].valley >= .24f) {
            stop = Bound::valley;
            if (!lateral)
                ++g.valley_stops;
            return false;
        }
        Vec3f dir = unit(hinge_transport(s, edge, w.dir));
        if (!lateral && length(flow[j]) > .8f) {
            float align = dot(dir, flow[j]);
            if (std::abs(align) < .28f && a.flow.flow[j].coherence > .6f)
                return false;
            const Vec3f blended = unit(dir + flow[j] * (align < 0 ? -.42f : .42f));
            Vec3f inward = cross(s.faces[j].normal, v[tri[(side + 1) % 3]] - v[tri[(side + 2) % 3]]);
            if (dot(blended, inward) > 0)
                dir = blended;
        }
        // Reverse the two shared barycentric coordinates across the twin.
        int k = (side + 1) % 3;
        float u = std::clamp(bary[k] + step * deriv[k], .0001f, .9999f);
        float next[3]{};
        next[(twin + 2) % 3] = u;
        next[(twin + 1) % 3] = 1 - u;
        w = {{j, {next[0], next[1], next[2]}}, dir};
        return true;
    }
    RibbonObservation observe(SurfaceRef ref, Vec3f t) const {
        int f = ref.face;
        return {ref, surface_position(s, ref), t, s.faces[f].normal, sat(a.flow.flow[f].coherence), g.faces[f].ridge};
    }
    void bounds(RibbonObservation &p) {
        for (int sign : {-1, 1}) {
            Walker w{p.witness, unit(cross(p.tangent, p.normal)) * float(sign)};
            float d = 0;
            Bound stop = Bound::missing;
            for (int k = 0; k < 48 && d < .22f * R; ++k) {
                float step;
                bool ok = advance(w, true, step, stop);
                if (!std::isfinite(step) || step > .24f * R)
                    break;
                d += step;
                if (!ok)
                    break;
            }
            if (d >= .22f * R) {
                d = .22f * R;
                stop = Bound::lower;
            }
            if (stop == Bound::missing && d > .002f * R)
                stop = Bound::lower;
            (sign < 0 ? p.left : p.right) = stop;
            (sign < 0 ? p.left_dist : p.right_dist) = d;
        }
    }
    void walk(VisibleSpan &span, SurfaceRef seed, Vec3f direction, float sign) {
        Walker w{seed, direction * sign};
        float arc = 0;
        int stamp = ++token;
        for (int k = 0; k < 768 && arc < 7 * R; ++k) {
            int f = w.ref.face;
            if (seen[f] == stamp)
                break;
            seen[f] = stamp;
            float step;
            Bound stop{};
            if (!advance(w, false, step, stop))
                break;
            arc += step;
            auto obs = observe(w.ref, w.dir * sign);
            auto &last = span.samples.back();
            if (length(obs.position - last.position) < .016f * R)
                continue;
            if (dot(obs.tangent, last.tangent) < .4f)
                break;
            if (span.samples.size() > 5 &&
                length(obs.position - span.samples[span.samples.size() - 5].position) < .04f * R)
                break;
            span.samples.push_back(obs);
            if (sign < 0 && a.field.upstream[w.ref.face] == w.ref.face)
                break;
        }
    }
    void seed(SurfaceRef ref, Seed kind, int rim = -1, bool braid = false, Vec3f tip_direction = {}) {
        const int f = ref.face;
        if (f < 0 || !exterior(f) || length(flow[f]) < .8f || g.faces[f].valley >= .24f)
            return;
        if (kind == Seed::crest)
            for (auto &q : owners[f])
                if (length(q.pos - surface_position(s, ref)) < .055f * R && std::abs(dot(q.tangent, flow[f])) > .85f)
                    return;
        Vec3f t = flow[f];
        if (kind == Seed::apex && dot(t, tip_direction) < 0)
            t = t * (-1.f);
        if (kind == Seed::rim && t.z > 0)
            t = t * (-1.f);
        VisibleSpan span;
        span.seed = kind;
        span.rim_id = rim;
        span.braid = braid;
        auto &points = span.samples;
        points.push_back(observe(ref, t));
        if (kind != Seed::parting) {
            walk(span, ref, t, -1);
            std::ranges::reverse(points);
        }
        if (kind == Seed::crest || kind == Seed::parting)
            walk(span, ref, t, 1);
        float arc = 0, score = 0;
        std::map<int, int> common;
        int supported = 0, duplicate = 0;
        for (std::size_t k = 0; k < points.size(); ++k) {
            auto &p = points[k];
            if (k)
                arc += length(p.position - points[k - 1].position);
            score += .4f * p.flow_conf + .6f * p.ridge_conf;
            if (p.ridge_conf > .17f)
                ++supported;
            bool near = false;
            int previous = -1;
            for (auto &q : owners[p.witness.face]) {
                if (q.id == previous || length(q.pos - p.position) > .06f * R ||
                    std::abs(dot(p.tangent, q.tangent)) < .82f)
                    continue;
                previous = q.id;
                ++common[q.id];
                near = true;
            }
            duplicate += int(near);
        }
        if (points.size() < 3 || arc < (kind == Seed::crest ? .25f : .09f) * R)
            return;
        if (kind == Seed::crest && (supported < 3 || duplicate > .55f * points.size()))
            return;
        // Suppress coincident traces, never union their supports. Distinct terminal
        // intervals may legitimately share their entire proximal corridor.
        if (kind != Seed::rim)
            for (auto [id, n] : common) {
                if (n > .47f * std::min(points.size(), spans[id].samples.size()))
                    return;
            }
        span.confidence = sat(score / points.size() + .18f +
                              (kind == Seed::rim    ? .25f
                               : kind == Seed::apex ? .15f
                                                    : 0));
        for (auto &p : points) {
            bounds(p);
            gather(p.witness.face, .11f * R, true);
            for (int j : neighborhood)
                owners[j].push_back({int(spans.size()), p.position, p.tangent});
        }
        spans.push_back(std::move(span));
    }
    // A horizontal patch on one curl is not a shared fringe cut. Vote with
    // disjoint level runs, then require local front-sheet support across gaps.
    std::optional<RimCurveEvidence> shared_cut() const {
        std::vector<Vec3f> lip;
        for (auto run : s.bang_rim.runs) {
            auto p = std::span(s.bang_rim.knots).subspan(run.first, run.count);
            if (p.size() < 2)
                continue;
            float level = 0;
            std::vector<float> heights;
            for (size_t j = 1; j < p.size(); ++j) {
                float dy = p[j].y - p[j - 1].y;
                if (std::abs(p[j].z - p[j - 1].z) < .22f * dy) {
                    level += dy;
                    heights.push_back((p[j].z + p[j - 1].z) * .5f);
                }
            }
            float width = p.back().y - p.front().y;
            if (width < .065f * R || level < .4f * width)
                continue;
            std::ranges::sort(heights);
            float z = heights[heights.size() / 2];
            lip.push_back({p.front().y, p.back().y, z});
        }
        const auto O = s.cranial.head_center;
        for (auto l : lip) {
            float lo = l.x, hi = l.y;
            std::vector<float> levels;
            for (auto q : lip)
                if (std::abs(q.z - l.z) < .014f * R) {
                    lo = std::min(lo, q.x);
                    hi = std::max(hi, q.y);
                    levels.push_back(q.z);
                }
            if (hi - lo < .58f * R || (levels.size() < 3 && l.y - l.x < .58f * R))
                continue;
            std::ranges::sort(levels);
            float z = levels[levels.size() / 2];
            std::vector<Vec3f> knots;
            for (auto k : s.bang_rim.knots)
                if (k.y >= lo - .09f * R && k.y <= hi + .09f * R && std::abs(k.z - z) < .018f * R)
                    knots.push_back({k.x, k.y, z});
            std::ranges::sort(knots, {}, &Vec3f::y);
            if (knots.size() < 3)
                continue;
            RimCurveEvidence cut;
            cut.blunt = true;
            for (auto q : knots) {
                if (!cut.points.empty()) {
                    auto p = cut.points.back();
                    if (q.y - p.y < .001f * R)
                        continue;
                    if (length(q - p) > .32f * R) {
                        cut.points.clear();
                        break;
                    }
                    int n = int(std::ceil((q.y - p.y) / (.035f * R)));
                    for (int j = 1; j < n; ++j) {
                        auto u = p + (q - p) * (float(j) / n);
                        auto hit = nearest_exterior(s, u + Vec3f{0, 0, .035f * R}, .085f * R, {{1, 0, 0}, .1f});
                        if (!hit || crosses_cavity(s, u, hit->position)) {
                            cut.points.clear();
                            break;
                        }
                        cut.points.push_back(u);
                    }
                    if (cut.points.empty())
                        break;
                }
                cut.points.push_back(q);
            }
            if (cut.points.size() >= 3 && cut.points.front().y < O.y && cut.points.back().y > O.y)
                return cut;
        }
        return {};
    }
    void rims() {
        auto cut = shared_cut();
        std::vector<RimCurveEvidence> runs;
        if (cut)
            runs.push_back(*cut);
        for (const auto run : s.bang_rim.runs) {
            RimCurveEvidence curve;
            for (auto k : std::span(s.bang_rim.knots).subspan(run.first, run.count)) {
                curve.points.push_back({k.x, k.y, k.z});
            }
            if (curve.points.size() < 2)
                continue;
            if (cut && curve.points.front().y <= cut->points.back().y && curve.points.back().y >= cut->points.front().y)
                continue;
            runs.push_back(std::move(curve));
        }
        for (auto &curve : runs) {
            const float width = curve.points.back().y - curve.points.front().y;
            int id = int(g.rims.size());
            g.rims.push_back(std::move(curve));
            const auto &line = g.rims.back().points;
            int count = std::max(1, int(std::round(width / (.125f * R))));
            for (int j = 0; j < count; ++j) {
                const float y = line.front().y + width * (j + .5f) / count;
                auto it = std::ranges::min_element(line, {}, [&](Vec3f p) { return std::abs(y - p.y); });
                // Launch from the outer lip, not an inward-facing underside face.
                auto hit = nearest_exterior(s, *it + Vec3f{0, 0, .035f * R}, .06f * R, {{1, 0, 0}, .15f});
                if (!hit || length(hit->position - *it) > .065f * R || crosses_cavity(s, hit->position, *it))
                    continue;
                auto end = nearest_exterior(s, *it, (g.rims[id].blunt ? .065f : .008f) * R,
                                            {{}, -1.f, s.faces[hit->ref.face].component});
                if (!end)
                    continue;
                auto size = spans.size();
                seed(hit->ref, Seed::rim, id);
                if (spans.size() == size)
                    continue;
                auto &v = spans.back().samples;
                if (length(end->position - v.back().position) > .001f * R) {
                    auto p = observe(end->ref, unit(end->position - v.back().position));
                    bounds(p);
                    v.push_back(p);
                }
            }
        }
    }
    void trace() {
        rims();
        tips = sculpted_card_tips(a, flow);
        for (auto tip : tips)
            seed(tip.apex, Seed::apex, -1, tip.braid_lobe, tip.direction);
        std::vector<int> peaks;
        for (int i = 0; i < int(g.faces.size()); ++i) {
            auto &p = g.faces[i];
            if (p.ridge < .17f || p.valley >= .24f)
                continue;
            gather(i, .075f * R);
            bool maximum = true;
            for (int j : neighborhood) {
                auto &q = g.faces[j];
                const auto d = q.center - p.center;
                if (std::abs(dot(d, p.tangent)) < .52f * length(d) && q.ridge > p.ridge) {
                    maximum = false;
                    break;
                }
            }
            if (maximum)
                peaks.push_back(i);
        }
        std::stable_sort(peaks.begin(), peaks.end(),
                         [&](int i, int j) { return g.faces[i].ridge > g.faces[j].ridge; });
        for (int i : peaks)
            seed({i, {1.f / 3, 1.f / 3, 1.f / 3}}, Seed::crest);
        std::vector<Vec3f> roots;
        auto part = [&](SurfaceRef ref) {
            auto p = surface_position(s, ref);
            for (auto q : roots)
                if (length(p - q) < .105f * R)
                    return;
            roots.push_back(p);
            seed(ref, Seed::parting);
        };
        for (auto k : s.parting.knots)
            for (float sign : {-1.f, 1.f}) {
                auto hit = nearest_exterior(s, {k.x, k.y + sign * .06f * R, k.z}, .10f * R, {{0, 0, 1}, .25f});
                if (hit)
                    part(hit->ref);
            }
        for (auto r : a.flow.seeds)
            if (r.kind == SeedKind::crown && r.surface.face >= 0)
                part(r.surface);
    }

    // Clip a bridge chord's parallel rays against each foreground triangle.
    // Along a chord both barycentrics and signed ray depth are affine, so a
    // union of intervals proves coverage between samples, including both ends.
    bool covered(Vec3f p, Vec3f q, Vec3f axis, ComponentId component) const {
        std::vector<std::pair<double, double>> intervals;
        for (int f = 0; f < int(s.faces.size()); ++f) {
            const auto n = s.faces[f].normal;
            const float facing = dot(n, axis);
            if (!exterior(f) || s.faces[f].component != component || facing < .25f)
                continue;
            const auto t = s.mesh.triangles[f];
            const auto &v = s.mesh.vertices;
            float d0 = dot(v[t[0]] - p, n) / facing, d1 = dot(v[t[0]] - q, n) / facing;
            double lo = 0, hi = 1;
            auto clip = [&](double a0, double a1) {
                if (a0 < 0 && a1 < 0)
                    return false;
                if (a0 < 0)
                    lo = std::max(lo, a0 / (a0 - a1));
                if (a1 < 0)
                    hi = std::min(hi, a0 / (a0 - a1));
                return lo <= hi;
            };
            if (!clip(d0 + .000001f * R, d1 + .000001f * R) || !clip(.24f * R - d0, .24f * R - d1))
                continue;
            bool inside = true;
            for (int k = 0; k < 3; ++k) {
                Vec3f x = v[t[k]], inward = unit(cross(n, v[t[(k + 1) % 3]] - x));
                if (!clip(dot(p + axis * d0 - x, inward) + 1e-6f * R, dot(q + axis * d1 - x, inward) + 1e-6f * R)) {
                    inside = false;
                    break;
                }
            }
            if (inside)
                intervals.emplace_back(lo, hi);
        }
        std::ranges::sort(intervals);
        double end = 0;
        for (auto [l, r] : intervals) {
            if (l > end)
                break;
            end = std::max(end, r);
        }
        return end >= 1;
    }
    std::optional<HiddenSpan> bridge(const RibbonObservation &x, const RibbonObservation &y) {
        const Vec3f d = y.position - x.position, axis = unit(d);
        const float gap = length(d), turn = dot(x.tangent, y.tangent);
        if (gap < .045f * R || gap > .45f * R || turn < .74f || dot(x.normal, y.normal) < .45f ||
            dot(axis, x.tangent) < .78f || dot(axis, y.tangent) < .78f)
            return {};
        const auto nx = unit(x.normal + y.normal), lateral = unit(cross(x.tangent + y.tangent, nx));
        const float drift = std::abs(dot(d, lateral));
        if (drift > .045f * R || drift > .27f * gap)
            return {};
        HiddenSpan h;
        const int steps = std::max(8, int(std::ceil(gap / (.009f * R))));
        h.points.push_back(x.position);
        float peak = 0;
        for (int k = 1; k < steps; ++k) {
            const float t = float(k) / steps, u = 1 - t;
            auto p = x.position + d * (t * t * (3 - 2 * t)) + (x.tangent * u - y.tangent * t) * (gap * t * u);
            // Query from outside: a ray started on the hidden sheet can hit
            // the sheet itself before it reaches the covering layer.
            auto hit = ray_cast(s.mesh, s.exterior_bvh, p + nx * (.24f * R), nx * -1.f, .24f * R);
            if (hit) hit->distance = dot(hit->position - p, nx);
            if (!hit || hit->distance < .002f * R || dot(hit->normal, nx) < .25f || hit->ref.face == x.witness.face ||
                hit->ref.face == y.witness.face || crosses_cavity(s, h.points.back(), p) ||
                crosses_cavity(s, p, hit->position) ||
                (s.explicit_head &&
                 test_explicit_head_band(s, p, .002f * R, 0) == HeadBandStatus::inside_or_touching))
                return {};
            // Demand a continuous foreground sheet, not isolated hits on either bank.
            if (!h.depth_order.empty()) {
                const auto &last = h.depth_order.back();
                if (s.faces[last.covering_face].component != s.faces[hit->ref.face].component ||
                    length(last.hit - hit->position) > .035f * R)
                    return {};
            }
            peak = std::max(peak, hit->distance);
            h.points.push_back(p);
            h.depth_order.push_back({hit->ref.face, hit->position, hit->distance});
        }
        if (peak < .018f * R || crosses_cavity(s, h.points.back(), y.position))
            return {};
        h.points.push_back(y.position);
        const auto component = s.faces[h.depth_order.front().covering_face].component;
        for (std::size_t k = 1; k < h.points.size(); ++k)
            if (!covered(h.points[k - 1], h.points[k], nx, component))
                return {};
        h.cost = gap / R + 2 * (1 - turn) + 4 * drift / R;
        auto pair = priors.pairs.find({x.witness.face, y.witness.face});
        if (pair != priors.pairs.end()) {
            const auto &p = pair->second->continuation;
            h.cost += .15f * (p.value[1] * p.confidence[1] - p.value[0] * p.confidence[0]);
        }
        return h;
    }

    // A true-twin walk can remain on the underlying sheet through an overlap.
    // Split only bracketed runs of occlusion; keep both sides of the original
    // track and require the same independent bridge certificate as a new link.
    void split_occlusions(RibbonHypothesis &h, VisibleSpan &&v) {
        const auto &p = v.samples;
        auto occluded = [&](const RibbonObservation &q) {
            auto hit = ray_cast(s.mesh, s.exterior_bvh, q.position + q.normal * (.24f * R),
                                q.normal * -1.f, .22f * R);
            return hit && hit->ref.face != q.witness.face && dot(hit->normal, q.normal) > .25f;
        };
        std::size_t start = 0;
        for (std::size_t k = 1; k + 2 < p.size(); ++k) {
            if (!occluded(p[k]) || occluded(p[k-1])) continue;
            const auto first = k;
            while (k+1 < p.size() && occluded(p[k+1])) ++k;
            if (k+2 >= p.size() || k < first+2 || first <= start) continue;
            auto b = bridge(p[first], p[k]);
            if (!b) { ++g.rejected_bridges; continue; }
            VisibleSpan piece;
            piece.seed = v.seed;
            piece.confidence = v.confidence;
            piece.samples.assign(p.begin()+start,p.begin()+first+1);
            h.visible_spans.push_back(std::move(piece));
            h.hidden_spans.push_back(std::move(*b));
            start = k;
        }
        v.samples.erase(v.samples.begin(),v.samples.begin()+start);
        h.visible_spans.push_back(std::move(v));
    }

    // Visible joins must remain in the same connected crest corridor. A
    // proximity query alone can switch sheets where parallel locks touch.
    bool connected(FaceId i, FaceId j, Vec3f p, Vec3f q) {
        if (i == j)
            return true;
        neighborhood = {i};
        seen[i] = ++token;
        for (size_t k = 0; k < neighborhood.size() && k < 48; ++k) {
            int f = neighborhood[k];
            for (int e = 3 * f; e < 3 * f + 3; ++e) {
                int t = s.topology.twin[e];
                if (t < 0 || crease[e] >= .24f || (a.flow.flow[f].cut_edges & (1 << (e % 3))))
                    continue;
                int m = t / 3;
                if (seen[m] == token || !exterior(m) || g.faces[m].valley >= .24f ||
                    dot(s.faces[m].normal, s.faces[f].normal) < .5f)
                    continue;
                if (m == j)
                    return true;
                if (length(g.faces[m].center - (p + q) * .5f) > .075f * R)
                    continue;
                seen[m] = token;
                neighborhood.push_back(m);
            }
        }
        return false;
    }
    struct Join {
        std::vector<RibbonObservation> visible;
        std::optional<HiddenSpan> hidden;
        size_t trim{};
        float cost{};
    };
    // Two walks often share the last few faces before one wanders off the
    // ridge. Splice only a monotone run with two independent sheet witnesses.
    bool overlap(const VisibleSpan &a0, const VisibleSpan &b, Join &link) {
        const auto &x = a0.samples, &y = b.samples;
        if (x.size() < 4 || y.size() < 5)
            return false;
        auto &tip = x.back();
        float best = .034f * R;
        size_t j = 0;
        for (size_t k = 2; k + 2 < y.size(); ++k) {
            float d = length(tip.position - y[k].position);
            if (d < best && dot(tip.tangent, y[k].tangent) > .85f) {
                best = d;
                j = k;
            }
        }
        if (!j || length(y.back().position - y[j].position) < .12f * R ||
            length(tip.position - y.front().position) > .48f * R)
            return false;
        auto &q = y[j];
        if (!connected(tip.witness.face, q.witness.face, tip.position, q.position))
            return false;
        float rise = std::max(q.ridge_conf, tip.ridge_conf);
        for (size_t k = j; k-- > 0;) {
            if (length(y[k].position - q.position) < .045f * R)
                continue;
            for (size_t t = x.size() - 1; t-- > 0;) {
                float span = length(x[t].position - tip.position);
                if (span > .15f * R)
                    break;
                if (span < .032f * R || length(x[t].position - y[k].position) > .034f * R ||
                    dot(x[t].tangent, y[k].tangent) < .85f ||
                    std::max({rise, x[t].ridge_conf, y[k].ridge_conf}) < .075f ||
                    !connected(x[t].witness.face, y[k].witness.face, x[t].position, y[k].position))
                    continue;
                if (dot(y[j + 1].position - tip.position, tip.tangent) <= 0)
                    return false;
                link.trim = j + 1;
                link.cost = .1f + best * 5 / R + (1 - dot(tip.tangent, q.tangent));
                return true;
            }
            break;
        }
        return false;
    }
    bool corridor(const RibbonObservation &x, const RibbonObservation &y, Join &link) {
        auto d = y.position - x.position;
        float gap = length(d), align = dot(x.tangent, y.tangent);
        if (gap < .002f * R || gap > .38f * R || align < .65f || dot(unit(d), y.tangent) < .6f ||
            dot(x.normal, y.normal) < .48f)
            return false;
        auto side = unit(cross(x.tangent + y.tangent, x.normal + y.normal));
        float drift = std::abs(dot(d, side));
        if (drift > std::min(.052f * R, .38f * gap))
            return false;
        auto last = x;
        int count = std::max(2, int(std::ceil(gap / (.024f * R))));
        float peak = std::max(x.ridge_conf, y.ridge_conf);
        for (int k = 1; k <= count; ++k) {
            float t = float(k) / count;
            auto sample = y;
            if (k < count) {
                auto p = x.position + d * t;
                auto hit = nearest_exterior(s, p, .035f * R,
                                            {unit(x.normal + y.normal), .55f, s.faces[x.witness.face].component});
                if (!hit || std::abs(dot(hit->position - p, side)) > .018f * R)
                    return false;
                auto dir = flow[hit->ref.face];
                if (std::abs(dot(dir, unit(d))) < .52f)
                    return false;
                sample = observe(hit->ref, dot(dir, d) < 0 ? dir * (-1.f) : dir);
                peak = std::max(peak, sample.ridge_conf);
                if (dot(sample.position - last.position, d) <= 0)
                    return false;
                link.visible.push_back(sample);
            }
            if (!connected(last.witness.face, sample.witness.face, last.position, sample.position))
                return false;
            last = sample;
        }
        if (peak < .075f && gap > .09f * R)
            return false;
        link.cost = gap / R + .6f * (1 - align) + 4 * drift / R;
        return true;
    }
    Endpoint terminal(const VisibleSpan &v) const {
        if (v.rim_id >= 0 && g.rims[v.rim_id].blunt)
            return Endpoint::ObservedCut;
        auto &end = v.samples.back();
        for (auto &tip : tips)
            if (length(surface_position(s, tip.apex) - end.position) < .038f * R && dot(tip.direction, end.tangent) > .45f)
                return Endpoint::ObservedApex;
        // Only trusted two-sided measurements can establish a rounded end.
        // A censored transverse search is not evidence for a broad tip.
        float shoulder = 0, distal = 0, span = 0;
        for (auto it = v.samples.rbegin(); it != v.samples.rend(); ++it) {
            float d = length(it->position - end.position) / R;
            if (d > .24f)
                break;
            if (it->left < Bound::valley || it->right < Bound::valley)
                continue;
            float w = (it->left_dist + it->right_dist) / R;
            if (d < .055f)
                distal = std::max(distal, w);
            else
                shoulder = std::max(shoulder, w);
        }
        if (v.rim_id >= 0) {
            auto &line = g.rims[v.rim_id].points;
            for (auto p : line)
                if (std::abs(p.z - end.position.z) < .017f * R)
                    span = std::max(span, std::abs(p.y - end.position.y) / R);
        }
        if (shoulder > .035f && distal > 0 && distal < .68f * shoulder)
            return Endpoint::ObservedApex;
        if (v.rim_id >= 0 && span > .075f && distal > .8f * shoulder && shoulder > .065f)
            return Endpoint::ObservedRound;
        // Test for a real boundary in a frame fitted over the last .1 R.
        // Probe across the lock, not only at its often noisy final face.
        auto base = end;
        for (auto it = v.samples.rbegin(); it != v.samples.rend(); ++it) {
            base = *it;
            if (length(base.position - end.position) > .10f * R)
                break;
        }
        auto t = unit(end.position - base.position);
        auto side = unit(cross(t, base.normal));
        auto n = unit(cross(side, t));
        if (length(side) > .9f && length(t) > .9f) {
            auto breadth = [&](float offset) {
                int count = 0;
                for (int j = -4; j <= 4; ++j) {
                    auto p = end.position + (t * offset + side * (.023f * j)) * R;
                    auto hit = nearest_exterior(s, p, .032f * R, {n, .25f, s.faces[end.witness.face].component});
                    if (hit && std::abs(dot(hit->position - p, t)) < .014f * R)
                        ++count;
                }
                return count;
            };
            int beyond = breadth(.052f);
            if (beyond <= 2) {
                int near = breadth(-.012f), body = breadth(-.09f);
                if (body >= 3 && near > 0 && near <= .8f * body)
                    return Endpoint::ObservedApex;
                if (body >= 5 && near >= .85f * body && span > .06f)
                    return Endpoint::ObservedRound;
            }
        }
        // A narrow boundary is different from a walker that merely ran out
        // of tangent support. Check the actual forward-facing sheet edge.
        if (v.rim_id >= 0 && span < .06f)
            return Endpoint::ObservedApex;
        if (length(t) > .9f) {
            int open = 0;
            for (float distance : {.042f, .073f, .105f}) {
                auto p = end.position + t * (distance * R);
                auto hit = nearest_exterior(s, p, .04f * R, {base.normal, .25f, s.faces[end.witness.face].component});
                if (!hit || dot(hit->position - end.position, t) < .60f * distance * R)
                    ++open;
            }
            if (open >= 2 && (v.rim_id >= 0 || end.ridge_conf > .12f || dot(end.normal, base.normal) < .78f ||
                              dot(end.normal, t) > .36f)) {
                if (distal > .8f * shoulder && shoulder > .08f)
                    return Endpoint::ObservedRound;
                return Endpoint::ObservedApex;
            }
        }
        return Endpoint::Unresolved;
    }

    // Continue an interrupted crest to a nearby measured apex when the
    // terminal trace was suppressed as a duplicate. Never span a valley.
    void recover_terminal(VisibleSpan &v, RibbonHypothesis &h) {
        h.terminal_state = terminal(v);
        if (h.terminal_state != Endpoint::Unresolved || v.rim_id >= 0)
            return;
        auto x = v.samples.back();
        float score = .8f;
        std::vector<RibbonObservation> tail;
        for (auto &tip : tips) {
            auto d = surface_position(s, tip.apex) - x.position;
            if (length(d) > .38f * R || dot(unit(d), x.tangent) < .72f)
                continue;
            Join candidate;
            auto y = observe(tip.apex, tip.direction);
            if (!corridor(x, y, candidate) || candidate.cost >= score)
                continue;
            score = candidate.cost;
            tail = std::move(candidate.visible);
            tail.push_back(y);
        }
        if (tail.empty())
            return;
        for (auto &p : tail)
            bounds(p);
        v.samples.insert(v.samples.end(), tail.begin(), tail.end());
        h.terminal_state = Endpoint::ObservedApex;
        ++h.continuations;
    }
    void cover() {
        // Minimum-cost path cover in the potential DAG. Each match saves one
        // endpoint pair. Residual reverse edges let a later path displace a match.
        struct Arc {
            int to, reverse, cost, candidate;
            bool available;
        };
        int n = int(spans.size()), source = 2 * n, sink = source + 1;
        std::vector<std::vector<Arc>> net(sink + 1);
        std::vector<Join> candidates;
        auto add = [&](int u, int v, int cost, int candidate = -1) {
            int a0 = int(net[u].size()), b0 = int(net[v].size());
            net[u].push_back({v, b0, cost, candidate, true});
            net[v].push_back({u, a0, -cost, -1, false});
        };
        std::vector<float> progress(n);
        for (int i = 0; i < n; ++i) {
            add(source, i, 0);
            add(n + i, sink, 0);
            const auto &v = spans[i].samples;
            progress[i] = a.field.distance[v[v.size() / 2].witness.face];
        }
        for (int i = 0; i < n; ++i) {
            if (spans[i].seed == Seed::rim || spans[i].seed == Seed::apex)
                continue;
            for (int j = 0; j < n; ++j) {
                if (!(progress[i] < progress[j]) || spans[j].seed == Seed::parting)
                    continue;
                const auto &x = spans[i].samples.back(), &y = spans[j].samples.front();
                Vec3f d = y.position - x.position;
                if (length(d) > .48f * R)
                    continue;
                Join link;
                if (dot(unit(d), x.tangent) < .65f) {
                    if (!overlap(spans[i], spans[j], link))
                        continue;
                } else if (!corridor(x, y, link)) {
                    link.visible.clear();
                    link.hidden = bridge(x, y);
                    if (!link.hidden) {
                        ++g.rejected_bridges;
                        continue;
                    }
                    link.cost = link.hidden->cost;
                }
                if (link.cost >= .95f) {
                    ++g.rejected_bridges;
                    continue;
                }
                add(i, n + j, int(std::lround((link.cost - .95f) * 10000)), int(candidates.size()));
                candidates.push_back(std::move(link));
            }
        }
        for (;;) {
            std::vector<int> dist(sink + 1, 1000000000), parent(sink + 1), slot(sink + 1);
            std::vector<bool> queued(sink + 1);
            dist[source] = 0;
            std::deque<int> q{source};
            while (!q.empty()) {
                int u = q.front();
                q.pop_front();
                queued[u] = false;
                for (int k = 0; k < int(net[u].size()); ++k) {
                    const auto &e = net[u][k];
                    if (!e.available || dist[e.to] <= dist[u] + e.cost)
                        continue;
                    dist[e.to] = dist[u] + e.cost;
                    parent[e.to] = u;
                    slot[e.to] = k;
                    if (!queued[e.to]) {
                        queued[e.to] = true;
                        q.push_back(e.to);
                    }
                }
            }
            if (dist[sink] >= 0)
                break;
            for (int v = sink; v != source; v = parent[v]) {
                auto &e = net[parent[v]][slot[v]];
                e.available = false;
                net[v][e.reverse].available = true;
            }
        }
        std::vector<int> next(n, -1), link(n, -1);
        std::vector<bool> incoming(n);
        g.rejected_bridges += unsigned(candidates.size());
        for (int i = 0; i < n; ++i)
            for (auto e : net[i])
                if (e.candidate >= 0 && !e.available) {
                    next[i] = e.to - n;
                    link[i] = e.candidate;
                    incoming[next[i]] = true;
                    --g.rejected_bridges;
                }
        for (int i = 0; i < n; ++i)
            if (!incoming[i]) {
                RibbonHypothesis h;
                auto &root = spans[i].samples.front();
                if (auto pin = pin_to_scalp(s.scalp, root.position);
                    pin && length(scalp_pin_position(s.scalp, *pin) - root.position) < .04f * R)
                    h.root_state = Endpoint::ScalpRoot;
                auto current = std::move(spans[i]);
                for (int j = i; link[j] >= 0; j = next[j]) {
                    auto &join = candidates[link[j]];
                    auto &tail = spans[next[j]];
                    if (join.hidden) {
                        split_occlusions(h, std::move(current));
                        h.hidden_spans.push_back(std::move(*join.hidden));
                        current = std::move(tail);
                    } else {
                        for (auto &p : join.visible)
                            bounds(p);
                        auto &v = current.samples;
                        v.insert(v.end(), join.visible.begin(), join.visible.end());
                        v.insert(v.end(), tail.samples.begin() + join.trim, tail.samples.end());
                        current.confidence = (current.confidence + tail.confidence) * .5f;
                        current.braid |= tail.braid;
                        current.rim_id = tail.rim_id;
                        ++h.continuations;
                    }
                }
                recover_terminal(current, h);
                split_occlusions(h, std::move(current));
                for (auto &v : h.visible_spans)
                    h.confidence += v.confidence;
                h.confidence /= float(h.visible_spans.size());
                g.hypotheses.push_back(std::move(h));
            }
    }

    void extend_roots() {
        const auto O = s.cranial.head_center;
        const int count = int(g.faces.size());
        std::vector<float> distance(count, INFINITY);
        std::vector<int> upstream(count, invalid_id);
        std::vector<Endpoint> origin(count);
        std::priority_queue<std::pair<float, int>, std::vector<std::pair<float, int>>, std::greater<>> queue;
        for (int f = 0; f < count; ++f) {
            if (!exterior(f))
                continue;
            auto p = g.faces[f].center;
            auto v = (p - O) * (1 / R);
            bool part = s.parting.split() && v.z > .65f && p.x >= s.parting.knots.front().x &&
                        p.x <= s.parting.knots.back().x && std::abs(s.parting.distance(p)) < .045f * R;
            if (!part && (v.z < .95f || std::hypot(v.x, v.y) > .86f || s.faces[f].normal.z < .43f))
                continue;
            origin[f] = part ? Endpoint::PartRoot : Endpoint::CrownRoot;
            distance[f] = 0;
            queue.emplace(0.f, f);
        }
        while (!queue.empty()) {
            auto [cost, f] = queue.top();
            queue.pop();
            if (cost != distance[f] || cost > 4 * R)
                continue;
            for (int k = 0; k < 3; ++k) {
                const int edge = 3 * f + k, twin = s.topology.twin[edge];
                if (twin < 0)
                    continue;
                const int next = twin / 3;
                if (!exterior(next) || g.faces[next].center.z < O.z - .28f * R ||
                    dot(s.faces[f].normal, s.faces[next].normal) < .32f ||
                    crosses_part(s, g.faces[f].center, g.faces[next].center))
                    continue;
                auto d = g.faces[next].center - g.faces[f].center;
                const auto dir = unit(d);
                const float align = dot(dir, unit(flow[f] + flow[next]));
                float step = length(d) * (1 + 1.4f * (1 - std::abs(align)) + .65f * std::max(0.f, -align) +
                                          4 * crease[edge] + ((a.flow.flow[f].cut_edges & (1 << k)) ? 2.f : 0.f) + .6f * (1 - g.faces[next].ridge));
                if (cost + step < distance[next]) {
                    distance[next] = cost + step;
                    upstream[next] = f;
                    origin[next] = origin[f];
                    queue.emplace(distance[next], next);
                }
            }
        }
        for (auto &h : g.hypotheses) {
            const auto &trace = h.visible_spans.front();
            const auto &root = trace.samples.front();
            int face = root.witness.face;
            auto v = (root.position - O) * (1 / R);
            const auto end = (h.visible_spans.back().samples.back().position - O) * (1 / R);
            if (trace.braid || v.z < -.20f || v.z > 1.40f || std::abs(v.y) > 1.25f ||
                (end.z > 1.18f && end.z > v.z + .12f))
                continue;
            auto identity = origin[face];
            std::vector<SurfaceRef> path;
            constexpr Vec3f bary{1.f / 3, 1.f / 3, 1.f / 3};
            auto follow = [&](int start, Vec3f last) {
                float arc = 0;
                while (upstream[start] >= 0) {
                    int next = upstream[start];
                    arc += length(g.faces[next].center - g.faces[start].center);
                    start = next;
                    auto p = g.faces[start].center;
                    if (length(p - last) >= .057f * R || upstream[start] < 0) {
                        path.push_back({start, bary});
                        last = p;
                    }
                }
                return arc;
            };
            float arc = follow(face, root.position);
            const bool reversed = !path.empty() && arc > .16f * R &&
                                  dot(unit(root.position - surface_position(s, path.front())), root.tangent) < -.56f;
            if (identity == Endpoint::Unresolved || arc > 1.85f * R || reversed) {
                // Some sculpted locks are separate sheets. Follow a sampled exterior
                // corridor to a reachable upper bank before following its true twins.
                if (v.x < .45f || v.z < .12f)
                    continue;
                path.clear();
                struct Port { float score; int face; };
                std::vector<Port> ports;
                for (int f = 0; f < count; ++f) {
                    if (origin[f] == Endpoint::Unresolved || distance[f] > 1.4f * R)
                        continue;
                    auto p = g.faces[f].center;
                    auto d = p - root.position;
                    float gap = length(d) / R;
                    if (gap < .085f || gap > .66f || p.z < root.position.z - .12f * R ||
                        dot(root.normal, s.faces[f].normal) < .18f || dot(unit(d), root.tangent) > .22f)
                        continue;
                    ports.push_back({gap + .4f * distance[f] / R + .22f * dot(unit(d), root.tangent), f});
                }
                const size_t tries = std::min<size_t>(72, ports.size());
                std::partial_sort(ports.begin(), ports.begin() + tries, ports.end(), [](auto x, auto y) {
                    return std::pair{x.score, x.face} < std::pair{y.score, y.face};
                });
                bool linked = false;
                for (size_t i = 0; i < tries; ++i) {
                    int f = ports[i].face;
                    auto target = g.faces[f].center;
                    int steps = std::max(2, int(std::ceil(length(target - root.position) / (.045f * R))));
                    Vec3f previous = root.position;
                    path.clear();
                    for (int k = 1; k < steps; ++k) {
                        float u = float(k) / steps;
                        auto q = root.position + (target - root.position) * u;
                        auto n = unit(root.normal * (1 - u) + s.faces[f].normal * u);
                        auto hit = nearest_exterior(s, q, .068f * R, {n, .43f});
                        if (!hit || length(hit->position - previous) > .085f * R ||
                            crosses_part(s, previous, hit->position) || crosses_cavity(s, previous, hit->position))
                            break;
                        previous = hit->position;
                        path.push_back(hit->ref);
                    }
                    if (path.size() != size_t(steps - 1) || length(target - previous) > .085f * R ||
                        crosses_cavity(s, previous, target) || crosses_part(s, previous, target))
                        continue;
                    path.push_back({f, bary});
                    follow(f, target);
                    identity = origin[f];
                    linked = true;
                    break;
                }
                if (!linked)
                    continue;
            }
            if (path.empty()) {
                h.root_state = identity;
                continue;
            }
            for (size_t j = path.size(); j-- > 0;) {
                auto forward = j > 0 ? surface_position(s, path[j - 1]) : root.position;
                auto back = j + 1 < path.size() ? surface_position(s, path[j + 1]) : surface_position(s, path[j]);
                auto t = unit(plane(forward - back, s.faces[path[j].face].normal));
                if (length(t) < .9f)
                    continue;
                auto obs = observe(path[j], t);
                bounds(obs);
                h.proximal.push_back(obs);
            }
            if (!h.proximal.empty())
                h.root_state = identity;
        }
    }
    void unresolved() {
        ++token;
        for (int i = 0; i < int(s.faces.size()); ++i) {
            if (!exterior(i) || seen[i] == token || std::popcount(g.faces[i].resolved) >= 2)
                continue;
            ++g.unresolved_regions;
            neighborhood = {i};
            seen[i] = token;
            for (std::size_t j = 0; j < neighborhood.size(); ++j)
                for (int k = 0; k < 3; ++k) {
                    int h = s.topology.twin[3 * neighborhood[j] + k];
                    if (h < 0 || seen[h / 3] == token || std::popcount(g.faces[h / 3].resolved) >= 2)
                        continue;
                    seen[h / 3] = token;
                    neighborhood.push_back(h / 3);
                }
        }
    }
};
} // namespace

// A gravity chart supplements hinge tracing when hair continues well past
// the cranial chart. Require distal area, not a single long outlier.
void hanging_field(const SourceAnalysis &s, WlrEvidenceGraph &g) {
    const float R = s.cranial.skull_radius;
    auto rel = [&](int i) { return (g.faces[i].center - s.cranial.head_center) * (1 / R); };
    auto area = [&](int i) { return .5f * s.faces[i].twice_area / (R * R); };
    float central = 0, total = 0, distal = 0, depth = 0;
    float flank[2]{}, steep[2][6]{}, mass[2][6]{};
    for (int i = 0; i < int(g.faces.size()); ++i) {
        if (s.faces[i].classification != FaceClass::exterior)
            continue;
        auto p = rel(i);
        float w = area(i);
        int side = p.y > 0;
        if (p.z < -2.7f) {
            total += w;
            depth = std::max(depth, -p.z);
            if (std::abs(p.y) < .75f)
                central += w;
            else
                flank[side] += w;
            if (p.z < -5.f)
                distal += w;
        }
        int k = int(std::floor((-p.z - 2.f) / .44f));
        if (k >= 0 && k < 6 && std::abs(p.y) > .8f) {
            mass[side][k] += w;
            if (std::abs(s.faces[i].normal.z) > .60f)
                steep[side][k] += w;
        }
    }
    auto &h = g.hanging;
    bool paired = central < .16f * total && std::min(flank[0], flank[1]) > .22f * total;
    int bands[2]{};
    for (int j = 0; j < 2; ++j)
        for (int k = 0; k < 6; ++k)
            if (mass[j][k] > .10f && steep[j][k] > .24f * mass[j][k])
                ++bands[j];
    bool braided = paired && std::min(bands[0], bands[1]) >= 3;
    if (total < 4.f || (distal < .6f && !braided))
        return;
    h.paired = paired;
    h.braided = braided;
    int count = int((std::min(24.f, depth) - h.top) / h.step) + 1;
    h.sections.resize(count);
    for (int i = 0; i < int(g.faces.size()); ++i) {
        if (s.faces[i].classification != FaceClass::exterior)
            continue;
        auto p = rel(i);
        int k = int(std::round((-p.z - h.top) / h.step));
        if (k < 0 || k >= count || (paired && std::abs(p.y) < .65f && p.z > -2.2f))
            continue;
        if (p.z > -1.5f && p.x > .6f)
            continue;
        h.sections[k].push_back({p, area(i), i});
    }
}

RootRoute trace_attachment(const StructuralAnalysis &a, SurfaceRef distal) {
    const auto &s = a.source;
    const float R = s.cranial.skull_radius;
    constexpr Vec3f bary{1.f / 3, 1.f / 3, 1.f / 3};
    RootRoute route;
    if (distal.face < 0 || a.field.upstream.size() != s.faces.size())
        return route;
    route.stations.push_back(distal);
    auto from = surface_position(s, distal);
    float arc = 0;
    auto f = distal.face;
    for (size_t visited = 0; visited < s.faces.size(); ++visited) {
        const auto previous = a.field.upstream[f];
        if (previous < 0 || s.faces[previous].classification != FaceClass::exterior)
            return {};
        if (previous == f) {
            const auto p = surface_position(s, {f, bary});
            const auto rel = (p - s.cranial.head_center) * (1 / R);
            if (s.parting.split() && rel.z > .62f && std::abs(s.parting.distance(p)) < .075f * R)
                route.root = Endpoint::PartRoot;
            else if (rel.z >= .66f)
                route.root = Endpoint::CrownRoot;
            else if (auto pin = pin_to_scalp(s.scalp, p); pin &&
                     length(p - scalp_pin_position(s.scalp, *pin)) < .12f * R && !aperture_zone(s, p))
                route.root = Endpoint::ScalpRoot;
            else
                return {};
            if (length(surface_position(s, route.stations.back()) - p) > .012f * R)
                route.stations.push_back({f, bary});
            std::ranges::reverse(route.stations);
            return route;
        }
        const auto to = surface_position(s, {previous, bary});
        const auto step = length(to - from);
        if (step > .36f * R || crosses_cavity(s, from, to) || crosses_part(s, from, to) ||
            (step > .10f * R && !source_span_supported(s, from, to, .075f * R)))
            return {};
        arc += step;
        if (arc > 10 * R)
            return {};
        if (length(to - surface_position(s, route.stations.back())) >= .055f * R || a.field.upstream[previous] == previous)
            route.stations.push_back({previous, bary});
        from = to;
        f = previous;
    }
    return {};
}

RootRoute trace_coverage(const StructuralAnalysis &a, SurfaceRef seed, CoverageTrace mode) {
    const auto &s = a.source;
    const float R = s.cranial.skull_radius;
    const auto origin = surface_position(s, seed);
    const auto &face = s.faces[seed.face];
    const auto radial = (origin - s.cranial.head_center) * (1 / R);
    if (coverage_aperture(radial))
        return {};
    auto route = mode == CoverageTrace::geodesic ? trace_attachment(a, seed) : RootRoute{};
    auto uphill = plane(Vec3f{0, 0, 1}, face.normal);
    if (length(uphill) < .3f)
        uphill = plane(radial * -1.f + Vec3f{-.35f, 0, 0}, face.normal);
    auto walk = [&](std::vector<SurfaceRef> &stations, Vec3f heading, bool proximal, int steps) {
        auto direction = unit(heading);
        const float step = (mode == CoverageTrace::meridian ? .069f : .093f) * R;
        for (int i = 0; i < steps; ++i) {
            const auto ref = stations.back();
            const auto from = surface_position(s, ref);
            const auto n = s.faces[ref.face].normal;
            auto tangent = unit(plane(direction, n));
            const auto &flow = a.flow.flow[ref.face];
            const float alignment = dot(tangent, flow.tangent_axis);
            if (mode == CoverageTrace::meridian) {
                auto gravity = plane(Vec3f{0, 0, proximal ? 1.f : -1.f}, n);
                if (length(gravity) > .20f && dot(unit(gravity), tangent) > -.15f)
                    tangent = unit(tangent * .55f + unit(gravity) * .45f);
            }
            if (std::abs(alignment) > .33f && length(flow.tangent_axis) > .9f) {
                const float gain = mode == CoverageTrace::meridian ? .24f : .65f;
                tangent = unit(tangent + flow.tangent_axis * std::copysign(gain * flow.coherence, alignment));
            }
            if (length(tangent) < .9f)
                break;
            auto accepted = [&](const std::optional<SurfaceHit> &hit, float progress) {
                return hit && dot(hit->position - from, tangent) >= progress &&
                       !coverage_aperture((hit->position - s.cranial.head_center) * (1 / R)) &&
                       !crosses_cavity(s, from, hit->position) && !crosses_part(s, from, hit->position);
            };
            auto hit = nearest_exterior_seeded(s, from + tangent * step, .075f * R, {n, .27f, face.component}, ref.face);
            if (!accepted(hit, .44f * step)) {
                // Try a short, witnessed continuation across a tessellation seam.
                hit = nearest_exterior(s, from + tangent * (.65f * step), .086f * R, {n, .42f});
                if (!accepted(hit, .25f * step) ||
                    !source_span_supported(s, from, hit->position, .048f * R))
                    break;
            }
            // Keep the course moving across the shell and stop when it doubles back.
            if (stations.size() > 5 && length(hit->position - surface_position(s, stations[stations.size() - 5])) < .17f * R)
                break;
            stations.push_back(hit->ref);
            direction = unit(tangent * .4f + unit(hit->position - from) * .6f);
            if (proximal && i >= 2 && hit->position.z >= s.cranial.head_center.z + .89f * R)
                break;
        }
    };
    if (route.stations.size() >= 2 && std::ranges::none_of(route.stations, [&](SurfaceRef ref) {
            return coverage_aperture((surface_position(s, ref) - s.cranial.head_center) * (1 / R));
        })) {
        const auto u = route.stations.size() - 2;
        auto downstream = unit(origin - surface_position(s, route.stations[u]));
        walk(route.stations, downstream, false, 23);
        return route;
    }
    // Continue the Groom tangent field on the source shell where the discrete
    // predecessor path is interrupted by an overlap or a discontinuity.
    const auto predecessor = a.field.upstream[seed.face];
    if (mode != CoverageTrace::meridian && predecessor >= 0 && predecessor != seed.face) {
        const auto hint = surface_position(s, {predecessor, {1.f / 3, 1.f / 3, 1.f / 3}}) - origin;
        if (length(hint) > .018f * R && dot(unit(hint), unit(uphill)) > -.10f)
            uphill = unit(uphill) + unit(hint) * .65f;
    }
    std::vector<SurfaceRef> proximal{seed};
    walk(proximal, uphill, true, 38);
    const auto root = surface_position(s, proximal.back());
    route = {};
    if (root.z >= s.cranial.head_center.z + .66f * R)
        route.root = s.parting.split() && std::abs(s.parting.distance(root)) < .075f * R ? Endpoint::PartRoot : Endpoint::CrownRoot;
    else if (auto pin = pin_to_scalp(s.scalp, root); pin &&
             length(root - scalp_pin_position(s.scalp, *pin)) < .15f * R && !aperture_zone(s, root) &&
             scalp_approach_supported(s, scalp_pin_position(s.scalp, *pin), root))
        route.root = Endpoint::ScalpRoot;
    else
        return {};
    std::ranges::reverse(proximal);
    route.stations = std::move(proximal);
    walk(route.stations, uphill * -1.f, false, 29);
    return route;
}

RootRoute trace_visible_course(const StructuralAnalysis &a, SurfaceRef seed, Vec3f eye, bool forehead) {
    const auto &s = a.source;
    const float R = s.cranial.skull_radius;
    eye = unit(Vec3f{eye.x, eye.y, 0});
    if (length(eye) < .9f)
        return {};
    auto walk = [&](std::vector<SurfaceRef> &refs, float vertical, int limit) {
        for (int i = 0; i < limit; ++i) {
            const auto ref = refs.back();
            const auto p = surface_position(s, ref);
            const auto n = s.faces[ref.face].normal;
            const auto side = cross(Vec3f{0, 0, 1}, eye);
            const auto flow = a.flow.flow[ref.face].tangent_axis;
            const float h = dot(flow, side) * std::copysign(1.f, flow.z * vertical);
            const auto guide = side * (.029f * h * R);
            auto valid = [&](const std::optional<SurfaceHit> &hit) {
                return hit && vertical * (hit->position.z - p.z) > .029f * R &&
                       length(hit->position - p) < .25f * R &&
                       (!coverage_aperture((hit->position - s.cranial.head_center) * (1 / R)) ||
                        (forehead && hit->position.z >= s.cranial.head_center.z - .28f * R)) &&
                       !crosses_part(s, p, hit->position) && !crosses_cavity(s, p, hit->position) &&
                       source_span_supported(s, p, hit->position, (forehead ? .045f : .085f) * R);
            };
            const auto line = p + Vec3f{0, 0, vertical * .085f * R} + guide;
            auto hit = ray_cast(s.mesh, s.exterior_bvh, line + eye * (.16f * R), eye * -1.f, .32f * R);
            if (!valid(hit)) {
                auto tangent = unit(plane(Vec3f{0, 0, vertical}, n));
                hit = nearest_exterior(s, p + tangent * (.087f * R), .082f * R, {n, .37f});
                if (!valid(hit))
                    break;
            }
            refs.push_back(hit->ref);
            if (forehead && vertical < 0 && hit->position.z < s.cranial.head_center.z - .19f * R)
                break;
            if (vertical > 0 && hit->position.z > s.cranial.head_center.z + .92f * R)
                break;
        }
    };
    std::vector<SurfaceRef> proximal{seed};
    walk(proximal, 1, 42);
    auto root = surface_position(s, proximal.back());
    RootRoute route;
    if (root.z >= s.cranial.head_center.z + .68f * R) {
        route.root = Endpoint::CrownRoot;
    } else {
        route = trace_attachment(a, proximal.back());
        if (route.root == Endpoint::Unresolved)
            return {};
        route.stations.pop_back();
    }
    route.stations.insert(route.stations.end(), proximal.rbegin(), proximal.rend());
    walk(route.stations, -1, 37);
    return route;
}

WlrEvidenceGraph build_evidence(const StructuralAnalysis &a, const SolveOptions &o, const WlrNeuralPrior *p) {
    Builder b(a, o, p);
    for (int i = 0; i < int(a.source.faces.size()); ++i)
        if (b.exterior(i))
            b.measure(i);
    b.creases();
    b.trace();
    b.cover();
    b.extend_roots();
    b.unresolved();
    hanging_field(a.source, b.g);
    for (int i = 0; i < int(b.g.faces.size()); ++i) {
        auto &f = b.g.faces[i];
        for (int k = 0; k < 3; ++k)
            f.valley = std::max(f.valley, b.crease[3 * i + k]);
    }
    return std::move(b.g);
}

void dump_shadow(const char *path, const SourceAnalysis &s, const WlrEvidenceGraph &g) {
    std::ofstream out;
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out.open(path);
    out.imbue(std::locale::classic());
    out << std::setprecision(17) << std::boolalpha;
    auto xyz = [&](auto v) { out << '[' << v.x << ',' << v.y << ',' << v.z << ']'; };
    auto list = [&](const auto &items, auto write) {
        out << '[';
        bool first = true;
        for (const auto &v : items) {
            if (!first)
                out << ',';
            first = false;
            write(v);
        }
        out << ']';
    };
    out << "{\"schema\":\"wlr-shadow-1\",\"mesh_key\":\"" << mesh_key(s) << "\",\"origin_world\":";
    xyz(s.frame.origin_world);
    out << ",\"world_units_per_canonical_unit\":" << s.frame.world_units_per_canonical_unit
        << ",\"front_axis\":" << int(s.frame.front_axis) << ",\"skull_radius\":" << s.cranial.skull_radius
        << ",\"head_center\":";
    xyz(s.cranial.head_center);
    out << std::setprecision(9) << ",\"scales_R\":[0.025,0.05,0.10,0.20],\"face_ridge_score\":";
    list(g.faces, [&](auto &f) { out << f.ridge; });
    out << ",\"face_valley_score\":";
    list(g.faces, [&](auto &f) { out << f.valley; });
    out << ",\"face_resolved_mask\":";
    list(g.faces, [&](auto &f) { out << f.resolved; });
    out << ",\"face_persistence_mask\":";
    list(g.faces, [&](auto &f) { out << f.persistent; });
    out << ",\"face_exterior\":";
    list(s.faces, [&](auto &f) { out << int(f.classification == FaceClass::exterior); });
    out << ",\"rim_curves\":";
    list(g.rims, [&](const auto &r) {
        out << "{\"blunt\":" << r.blunt << ",\"points\":";
        list(r.points, xyz);
        out << '}';
    });
    constexpr const char *bounds[]{"missing", "lower", "valley", "rim"};
    constexpr const char *seeds[]{"crest", "apex", "rim", "parting"};
    unsigned id = 0;
    out << ",\"hypotheses\":";
    list(g.hypotheses, [&](const RibbonHypothesis &h) {
        const auto &end = h.visible_spans.back();
        const bool rim = end.rim_id >= 0, blunt = rim && g.rims[end.rim_id].blunt;
        out << "{\"id\":" << id++ << ",\"confidence\":" << h.confidence << ",\"role_hint\":\""
            << (blunt       ? "BluntFringe"
                : end.braid ? "BraidBead"
                            : "MainLock")
            << "\",\"root_state\":\"" << endpoint_name(h.root_state) << "\",\"terminal_state\":\""
            << endpoint_name(h.terminal_state) << "\",\"visible_links\":" << h.continuations
            << ",\"reaches_rim\":" << rim << ",\"rim_id\":" << end.rim_id << ",\"terminal_kind_hint\":\""
            << (blunt                                         ? "blunt"
                : h.terminal_state == Endpoint::ObservedApex  ? "pointed"
                : h.terminal_state == Endpoint::ObservedRound ? "rounded"
                : rim                                         ? "rim"
                                                              : "unresolved")
            << "\",\"root_pos\":";
        xyz(h.visible_spans.front().samples.front().position);
        out << ",\"tip_pos\":";
        xyz(end.samples.back().position);
        out << ",\"visible_spans\":";
        list(h.visible_spans, [&](const VisibleSpan &v) {
            out << "{\"seed\":\"" << seeds[int(v.seed)] << "\",\"points\":";
            list(v.samples, [&](auto &p) { xyz(p.position); });
            out << ",\"faces\":";
            list(v.samples, [&](auto &p) { out << p.witness.face; });
            out << ",\"left_dist\":";
            list(v.samples, [&](auto &p) { out << p.left_dist; });
            out << ",\"right_dist\":";
            list(v.samples, [&](auto &p) { out << p.right_dist; });
            out << ",\"bound_type\":";
            list(v.samples,
                 [&](auto &p) { out << "[\"" << bounds[int(p.left)] << "\",\"" << bounds[int(p.right)] << "\"]"; });
            out << '}';
        });
        out << ",\"hidden_spans\":";
        list(h.hidden_spans, [&](const HiddenSpan &b) {
            out << "{\"points\":";
            list(b.points, xyz);
            out << ",\"cost\":" << b.cost
                << ",\"occluder_verified\":" << (b.depth_order.size() + 2 == b.points.size())
                << ",\"depth_order_pairs\":";
            unsigned k = 1;
            list(b.depth_order, [&](auto &v) {
                out << "{\"behind_sample\":" << k++ << ",\"front_face\":" << v.covering_face
                    << ",\"clearance\":" << v.clearance << ",\"hit\":";
                xyz(v.hit);
                out << '}';
            });
            out << '}';
        });
        out << '}';
    });
    out << ",\"rejected_bridges\":" << g.rejected_bridges << ",\"unresolved_regions\":" << g.unresolved_regions
        << ",\"valley_stops\":" << g.valley_stops << "}\n";
    out.close();
}
} // namespace mtg::wlr
#endif
