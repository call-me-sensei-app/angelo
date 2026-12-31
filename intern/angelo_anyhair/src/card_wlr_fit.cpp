#include "card_wlr.hpp"
#if defined(MTG_BUILD_CARDS_V2)
#include <map>
#include <numbers>
#include <numeric>
#include <set>

namespace mtg::wlr {
namespace fit {
using namespace structural_math;
using Coeff = std::array<double, 12>;
struct Target {
    double u, lo, hi, weight;
};
struct Data : std::vector<Target> {
    void pin(double u, double x, double weight = 1) { push_back({u, x, x, weight}); }
};
// Open uniform cubic basis. A row touches at most four adjacent unknowns.
struct Spline {
    int n;
    Coeff c{};
    Coeff basis(double t) const {
        Coeff b{};
        t = std::clamp(t, 0., 1.);
        if (t == 1) {
            b[n - 1] = 1;
            return b;
        }
        double x = t * (n - 3);
        auto knot = [&](int i) { return double(std::clamp(i - 3, 0, n - 3)); };
        b[3 + int(x)] = 1;
        for (int d = 1; d <= 3; ++d)
            for (int i = 3 - d; i < n; ++i) {
                double l = knot(i + d) - knot(i), r = knot(i + d + 1) - knot(i + 1);
                b[i] = (l > 0 ? (x - knot(i)) * b[i] / l : 0) +
                       (r > 0 && i + 1 < n ? (knot(i + d + 1) - x) * b[i + 1] / r : 0);
            }
        return b;
    }
    double operator()(double u) const {
        auto b = basis(u);
        return std::inner_product(b.begin(), b.begin() + n, c.begin(), 0.);
    }
    // Lower diagonals 0..3 of the normal matrix. Project each observation
    // onto its interval before robustification; inactive inequalities cost zero.
    void solve(const Data &obs, double bend, double delta) {
        for (int pass = 0; pass < 9; ++pass) {
            double a[12][4]{};
            Coeff rhs{};
            auto row = [&](const Coeff &b, double y, double w) {
                for (int i = 0; i < n; ++i)
                    if (b[i] != 0) {
                        rhs[i] += w * y * b[i];
                        for (int j = std::max(0, i - 3); j <= i; ++j)
                            a[i][i - j] += w * b[i] * b[j];
                    }
            };
            for (auto &p : obs) {
                const auto b = basis(p.u);
                double v = std::inner_product(b.begin(), b.begin() + n, c.begin(), 0.);
                double y = std::clamp(v, p.lo, p.hi), e = std::abs(v - y);
                if (p.lo != p.hi && e == 0)
                    continue;
                row(b, y, p.weight * (pass ? std::min(1., delta / std::max(e, 1e-12)) : 1.));
            }
            for (int i = 1; i < n - 1; ++i) {
                Coeff b{};
                b[i - 1] = b[i + 1] = 1;
                b[i] = -2;
                row(b, 0, bend);
            }
            for (int i = 0; i < n; ++i) {
                a[i][0] += 1e-8;
                for (int j = std::max(0, i - 3); j <= i; ++j) {
                    double z = a[i][i - j];
                    for (int k = std::max(0, i - 3); k < j; ++k)
                        z -= a[i][i - k] * a[j][j - k];
                    if (j == i)
                        a[i][0] = std::sqrt(std::max(1e-12, z));
                    else {
                        a[i][i - j] = z / a[j][0];
                        rhs[i] -= a[i][i - j] * rhs[j];
                    }
                }
                rhs[i] /= a[i][0];
            }
            double change = 0;
            for (int i = n - 1; i >= 0; --i) {
                double x = rhs[i];
                for (int j = i + 1; j < std::min(i + 4, n); ++j)
                    x -= a[j][j - i] * c[j];
                x /= a[i][0];
                change = std::max(change, std::abs(c[i] - x));
                c[i] = x;
            }
            if (pass > 1 && change < 1e-6)
                break;
        }
    }
};
struct Curve {
    Spline x, y, z;
    explicit Curve(int n) : x{n}, y{n}, z{n} {}
    Vec3f operator()(double u) const { return {float(x(u)), float(y(u)), float(z(u))}; }
    void solve(const std::vector<Vec3f> &points, const std::vector<float> &arc, const std::vector<float> &weights,
               double bend) {
        Data a, b, c;
        for (std::size_t i = 0; i < points.size(); ++i) {
            const auto [p, q, r] = points[i];
            double u = arc[i] / arc.back();
            a.pin(u, p, weights[i]);
            b.pin(u, q, weights[i]);
            c.pin(u, r, weights[i]);
        }
        x.solve(a, bend, .025);
        y.solve(b, bend, .025);
        z.solve(c, bend, .025);
    }
};
Vec3f mix(Vec3f a, Vec3f b, float t) {
    return a + (b - a) * t;
}
Vec3f normal(Vec3f n, Vec3f t) {
    return unit(n - t * dot(n, t));
}
Vec3f at(const FittedRimCurve &r, float v) {
    int i =
        std::clamp(int(std::lower_bound(r.arc.begin(), r.arc.end(), v) - r.arc.begin()), 1, int(r.arc.size() - 1));
    return mix(r.points[i - 1], r.points[i],
               std::clamp((v - r.arc[i - 1]) / std::max(1e-9f, r.arc[i] - r.arc[i - 1]), 0.f, 1.f));
}
struct Assignment {
    int rim = -1;
    float u{}, lo{}, hi{};
};
std::vector<Assignment> rims(const SourceAnalysis &s, const WlrEvidenceGraph &g, WlrSolution &sol) {
    const float R = s.cranial.skull_radius;
    std::vector<Assignment> ids(g.hypotheses.size());
    for (const auto &raw : g.rims) {
        int id = int(sol.rims.size());
        FittedRimCurve r;
        std::vector<Vec3f> p;
        std::vector<float> arc{0}, w;
        for (auto v : raw.points) {
            if (!p.empty())
                arc.push_back(arc.back() + length(v - p.back() * R));
            p.push_back(v * (1 / R));
            w.push_back(1);
        }
        w.front() = w.back() = 12;
        Curve curve(4);
        curve.solve(p, arc, w, .035);
        // A supported level lip is fit in depth and lateral position without
        // letting a notched corner tilt the entire terminal plane.
        std::vector<float> levels;
        for (std::size_t j = 1; j < p.size(); ++j)
            if (std::abs(p[j].z - p[j - 1].z) < .22f * (p[j].y - p[j - 1].y))
                levels.push_back(.5f * (p[j].z + p[j - 1].z));
        std::ranges::sort(levels);
        for (int k = 0; k <= 16; ++k) {
            Vec3f v = curve(k / 16.) * R;
            if (raw.blunt && !levels.empty())
                v.z = R * levels[levels.size() / 2];
            r.arc.push_back(k ? r.arc.back() + length(v - r.points.back()) : 0.f);
            r.points.push_back(v);
        }
        std::vector<int> sorted;
        for (int j = 0; j < int(ids.size()); ++j) {
            auto &span = g.hypotheses[j].visible_spans.back();
            if (span.rim_id != id)
                continue;
            auto tip = span.samples.back().position;
            float best = INFINITY;
            for (int k = 1; k <= 16; ++k) {
                Vec3f edge = r.points[k] - r.points[k - 1];
                float f = std::clamp(dot(tip - r.points[k - 1], edge) / std::max(dot(edge, edge), 1e-16f), 0.f, 1.f);
                float d = length(tip - (r.points[k - 1] + edge * f));
                if (d < best) {
                    best = d;
                    ids[j] = {id, std::lerp(r.arc[k - 1], r.arc[k], f)};
                }
            }
            sorted.push_back(j);
        }
        std::stable_sort(sorted.begin(), sorted.end(), [&](int a, int b) { return ids[a].u < ids[b].u; });
        for (int k = 0; k < int(sorted.size()); ++k) {
            auto &a = ids[sorted[k]];
            a.lo = k ? .5f * (ids[sorted[k - 1]].u + a.u) : 0;
            a.hi = k + 1 < int(sorted.size()) ? .5f * (ids[sorted[k + 1]].u + a.u) : r.arc.back();
            a.u = std::clamp(a.u, std::lerp(a.lo, a.hi, .35f), std::lerp(a.lo, a.hi, .65f));
        }
        r.blunt = raw.blunt && !levels.empty();
        sol.rims.push_back(std::move(r));
    }
    return ids;
}
struct Samples {
    std::vector<Vec3f> pos;
    std::vector<float> arc, w;
    std::vector<const RibbonObservation *> obs;
    void push(Vec3f p, const RibbonObservation *o) {
        const float d = pos.empty() ? 0 : length(p - pos.back());
        if (!pos.empty() && d < 1e-5f)
            return;
        pos.push_back(p);
        arc.push_back((arc.empty() ? 0 : arc.back()) + d);
        w.push_back(o ? .65f + o->ridge_conf : 1.4f);
        obs.push_back(o);
    }
};
// Distances that merely exhaust a transverse search may cross multiple locks.
// They are weak censored observations, never upper bounds or exact widths.
void width_evidence(Data &width, float u, float d, Bound b, bool outside) {
    if (d < .006f || b == Bound::missing)
        return;
    auto logw = [](float x) { return std::log(std::max(.015f, 2 * x)); };
    if (b == Bound::lower)
        width.push_back({u, logw(d), INFINITY, d >= .219f ? .035 : .18});
    if (b == Bound::valley)
        width.push_back({u, logw(.85f * d), logw(1.15f * d), .72});
    if (b == Bound::rim)
        width.push_back({u, logw(d - .006f), logw(d + .006f), 1.1});
    if (outside)
        width.push_back({u, -INFINITY, logw(d + .006f), 2.});
}
constexpr int intervals = 48;
using Line = std::array<Vec3f, intervals + 1>;
struct Model {
    Samples sample;
    Line crest{}, source{}, n{}, lateral{};
    std::array<float, intervals + 1> width{}, arch{}, back{}, xi{};
    FittedRibbon ribbon;
    Assignment end;
    int color{};
    bool fringe{}, raised{}, posterior{}, braid{}, ahoge{};
};

bool prepare(Model &m, int id, const StructuralAnalysis &a, const RibbonHypothesis &h, const WlrSolution &sol) {
    const auto &s = a.source;
    const float R = s.cranial.skull_radius;
    const auto O = s.cranial.head_center;
    auto &r = m.ribbon;
    auto &v = m.sample;
    r.id = id;
    r.root_state = h.root_state;
    r.terminal_state = h.terminal_state;
    r.continuations = h.continuations;
    r.confidence = h.confidence;
    std::map<int, int> groups, bands;
    for (auto &p : h.proximal) {
        r.support.push_back(p.witness.face);
        v.push((p.position - O) * (1 / R), &p);
    }
    const auto prefix = v.pos.size();
    for (int j = 0; j < int(h.visible_spans.size()); ++j) {
        auto &span = h.visible_spans[j];
        m.braid |= span.braid;
        for (auto &p : span.samples) {
            int f = p.witness.face;
            r.support.push_back(f);
            v.push((p.position - O) * (1 / R), &p);
            int feature = a.flow.feature_by_face[f];
            if (feature >= 0)
                m.ahoge |= a.flow.features[feature].kind == FeatureKind::ahoge;
            int region = raised_region(s, a.flow, f);
            if (region >= 0)
                ++groups[region];
            if (!a.flow.braids.section_by_face.empty()) {
                int band = a.flow.braids.section_by_face[f];
                if (band >= 0)
                    ++bands[band];
            }
        }
        if (j < int(h.hidden_spans.size())) {
            const auto &gap = h.hidden_spans[j].points;
            for (int k = 1; k + 1 < int(gap.size()); ++k)
                v.push((gap[k] - O) * (1 / R), nullptr);
        }
    }
    if (v.pos.size() < 3 || v.arc.back() < .08f)
        return false;
    if (!groups.empty())
        r.bundle = std::ranges::max_element(groups, {}, [](auto p) { return p.second; })->first;
    if (!bands.empty()) {
        r.braid_band = std::ranges::max_element(bands, {}, [](auto p) { return p.second; })->first;
        m.braid = true;
    }
    r.length = v.arc.back() * R;
    if (prefix)
        r.root_extension = v.arc[prefix];
    auto tip = v.pos.back(), mid = v.pos[(v.pos.size() + prefix) / 2];
    m.posterior = mid.x < -.42f && std::abs(mid.y) < 1.15f;
    m.fringe = m.end.rim >= 0 || (tip.x > .65f && std::abs(tip.y) < .87f && tip.z > -.72f && tip.z < .2f);
    m.raised = r.bundle >= 0 && std::abs(mid.y) > .75f;
    m.ahoge |= tip.z > 1.24f && tip.z > v.pos.front().z + .16f && std::abs(tip.y) < .8f;
    if (m.end.rim >= 0) {
        r.rim = m.end.rim;
        r.rim_lo = m.end.lo;
        r.rim_hi = m.end.hi;
        const auto &rim = sol.rims[r.rim];
        v.pos.back() = (at(rim, m.end.u) - O) * (1 / R);
        if (rim.blunt && h.terminal_state == Endpoint::ObservedCut && m.end.hi - m.end.lo > .035f * R)
            r.terminal = End::blunt;
    }
    if (r.terminal == End::pointed && h.terminal_state == Endpoint::ObservedCut)
        return false;
    if (h.terminal_state == Endpoint::ObservedRound)
        r.terminal = End::rounded;
    r.role = r.terminal == End::blunt ? "BluntFringe"
             : m.ahoge                ? "Ahoge"
             : m.braid                ? "BraidBead"
             : m.raised               ? "Twintail"
             : m.fringe               ? "Fringe"
             : m.posterior            ? "Posterior"
                                      : "MainLock";
    v.w.front() = 8;
    v.w.back() = r.rim >= 0 ? 150 : 12;
    int count = std::clamp(6 + int(v.arc.back() * 1.8f), 6, 12);
    Curve C(count);
    C.solve(v.pos, v.arc, v.w, .17);
    Line tangent{}, base{};
    for (int i = 0; i <= intervals; ++i) {
        float u = float(i) / intervals;
        m.crest[i] = O + C(u) * R;
        tangent[i] = unit(C(u + .01) - C(u - .01));
        if (length(tangent[i]) < .9f)
            return false;
        if (!i)
            base[i] = normal(v.obs.front()->normal, tangent[i]);
        else
            base[i] = transport_section(base[i - 1], tangent[i - 1], tangent[i]);
        if (length(base[i]) < .9f)
            return false;
        auto it = std::lower_bound(v.arc.begin(), v.arc.end(), u * v.arc.back());
        int k = std::clamp(int(it - v.arc.begin()), 1, int(v.arc.size() - 1));
        m.source[i] =
            O + mix(v.pos[k - 1], v.pos[k], (u * v.arc.back() - v.arc[k - 1]) / (v.arc[k] - v.arc[k - 1])) * R;
    }
    const double prior = m.fringe ? .238 : m.posterior ? .395 : m.ahoge ? .074 : m.braid ? .210 : .320;
    Data W, X, A, B, T;
    double last = 0;
    for (int i = 0; i <= 6; ++i) {
        double u = i / 6.;
        W.pin(u, std::log(prior), .68);
        X.pin(u, 0, .55);
        A.pin(u, std::log(prior * .096), .4);
        B.pin(u, std::log(prior * .065), .4);
        if (m.fringe && r.terminal != End::blunt)
            W.push_back({u, std::log(.15), std::log(.32), 1.35});
        if (!m.braid && !m.ahoge && r.terminal != End::blunt)
            W.push_back({u, -INFINITY, std::log(std::max(.055f, .42f * v.arc.back())), 2.2});
    }
    for (int j = 0; j < int(v.pos.size()); ++j) {
        auto p = v.obs[j];
        if (!p)
            continue;
        float u = v.arc[j] / v.arc.back();
        int i = int(u * intervals + .5f);
        const auto lat = cross(tangent[i], base[i]);
        double angle = std::atan2(dot(lat, p->normal), dot(base[i], p->normal));
        angle = last + std::remainder(angle - last, 2 * std::numbers::pi);
        if (std::abs(angle - last) < 1.55) {
            T.pin(u, angle, .3 + p->flow_conf);
            last = angle;
        }
        float l = p->left_dist / R, d = p->right_dist / R;
        Vec3f b = unit(cross(p->tangent, p->normal));
        auto outside = [&](float x) {
            auto q = p->position + b * (x * R);
            return !ray_cast(s.mesh, s.exterior_bvh, q + p->normal * (.10f * R), p->normal * (-1), .24f * R);
        };
        // A wider prior only where both rails have compatible source support.
        if (!m.braid && !m.ahoge && r.terminal != End::blunt) {
            const float half = float(prior) * .5f;
            auto supports = [&](float sign) {
                const auto q = p->position + b * (sign * half * R);
                auto hit = nearest_exterior(s, q, .038f * R,
                                            {p->normal, .65f, s.faces[p->witness.face].component});
                return hit && !crosses_cavity(s, p->position, hit->position) &&
                       !crosses_part(s, p->position, hit->position);
            };
            if (supports(-1.f) && supports(1.f))
                W.push_back({u, std::log(prior), INFINITY, 1.9});
        }
        width_evidence(W, u, l, p->left, p->left == Bound::rim && outside(-l - .02f));
        width_evidence(W, u, d, p->right, p->right == Bound::rim && outside(d + .02f));
        if (l + d > .035f && p->left >= Bound::valley && p->right >= Bound::valley)
            X.pin(u, std::atanh(std::clamp((l - d) / (l + d), -.65f, .65f)), .8);
        float depth = 0;
        int hits = 0;
        for (float side : {-1.f, 1.f}) {
            auto q = p->position + b * (float(prior) * .43f * R * side);
            auto hit = nearest_exterior(s, q, .065f * R, {p->normal, .55f, s.faces[p->witness.face].component});
            if (hit) {
                depth += dot(q - hit->position, p->normal) / R;
                ++hits;
            }
        }
        if (hits == 2 && depth > .004f)
            A.pin(u, std::log(depth * .5), .36);
        auto inner = ray_cast(s.mesh, s.exterior_bvh, p->position - p->normal * (.002f * R), p->normal * (-1),
                              .12f * R, p->witness.face);
        if (inner && dot(inner->normal, p->normal) < -.35f)
            B.pin(u, std::log(std::max(.002f, inner->distance * .26f / R)), .32);
    }
    if (r.terminal == End::blunt)
        W.pin(1, std::log((m.end.hi - m.end.lo) / R), 25);
    Spline width{std::clamp(count - 3, 5, 8)}, xi{4}, arch{5}, back{4}, roll{std::clamp(count - 4, 4, 6)};
    width.c.fill(std::log(prior));
    width.solve(W, 4, .22);
    xi.solve(X, 2, .25);
    arch.solve(A, 3, .4);
    back.solve(B, 3, .4);
    roll.solve(T, 3, .34);
    for (int i = 0; i <= intervals; ++i) {
        double u = double(i) / intervals, t = roll(u);
        auto b = cross(tangent[i], base[i]);
        m.n[i] = unit(base[i] * float(std::cos(t)) + b * float(std::sin(t)));
        m.lateral[i] = unit(cross(tangent[i], m.n[i]));
        m.width[i] = R * float(std::clamp(std::exp(width(u)), .025, .48));
        m.xi[i] = float(std::tanh(xi(u)));
        m.arch[i] = std::clamp(R * float(std::exp(arch(u))), .002f * R, .28f * m.width[i]);
        m.back[i] = std::clamp(R * float(std::exp(back(u))), .002f * R, .24f * m.width[i]);
    }
    return true;
}

// A welded tail need not have a separate raised-region ID. Infer bilateral
// gathers from sustained lateral support and repeated changes of envelope.
void lateral_bundles(std::vector<Model> &models, const SourceAnalysis &s) {
    const float R = s.cranial.skull_radius;
    struct Profile {
        std::array<std::vector<float>, 24> bins;
        int count{}, lobes{}, throat{};
    };
    Profile profiles[2];
    int high = 0, highWide = 0, low = 0, lowCentral = 0;
    for (auto p : s.mesh.vertices) {
        auto q = (p - s.cranial.head_center) * (1 / R);
        if (q.z > .45f && q.z < .9f) {
            ++high;
            highWide += int(std::abs(q.y) > 1.28f);
        }
        if (q.z < -2.7f) {
            ++low;
            lowCentral += int(std::abs(q.y) < .75f);
        }
        const int k = int(std::floor((-q.z - .75f) / .17f));
        if (k >= 0 && k < 24 && std::abs(q.y) > 1.f)
            profiles[q.y > 0].bins[k].push_back(std::abs(q.y));
    }
    for (auto &p : profiles) {
        float w[24]{};
        for (int k = 0; k < 24; ++k) {
            auto &v = p.bins[k];
            if (v.size() < 8)
                continue;
            std::ranges::sort(v);
            w[k] = v[v.size() * 9 / 10];
            if (w[k] > 1.29f)
                ++p.count;
        }
        if (p.count < 10)
            return;
        float narrow = INFINITY;
        for (int k = 1; k < 22; ++k) {
            if (w[k] > 1 && k < 5 && w[k] < narrow) {
                p.throat = k;
                narrow = w[k];
            }
            if (w[k] > 1 && w[k] > w[k - 1] && w[k] >= w[k + 1] && w[k] - std::min(w[k + 1], w[k + 2]) > .055f &&
                w[k + 2] > 1)
                ++p.lobes;
        }
    }
    const bool split = low > 100 && lowCentral < .09f * low;
    if (!split && highWide < .12f * high)
        return;
    for (auto &m : models) {
        auto &r = m.ribbon;
        if (m.fringe || m.ahoge || m.braid)
            continue;
        auto p = m.sample.pos[m.sample.pos.size() / 2];
        auto &profile = profiles[p.y > 0];
        if (std::abs(p.y) < 1.f || p.z > .5f)
            continue;
        r.bundle = 1000000 + int(p.y > 0);
        m.raised = true;
        m.braid = split && profile.count >= 18 && profile.lobes >= 2 && p.z < -.75f;
        if (m.braid)
            r.braid_band = int((-p.z - .75f) / .5f);
        r.role = m.braid ? "BraidBead" : "Twintail";
        float z = -.835f - profile.throat * .17f;
        for (int k = 0; k <= intervals; ++k) {
            float dz = (m.source[k].z - s.cranial.head_center.z) / R - z;
            m.width[k] *= 1.f - .18f * std::exp(-18 * dz * dz);
        }
    }
}
struct Contact {
    int other, i, j;
    Vec3f axis;
    float desired;
};
void interactions(std::vector<Model> &models, WlrSolution &sol, float R) {
    const int count = int(models.size());
    std::vector<std::vector<Contact>> edges(count);
    int colors = 0;
    for (int i = 0; i < count; ++i) {
        auto &p = models[i];
        std::set<int> used;
        for (int j = 0; j < i; ++j) {
            auto &q = models[j];
            const bool bundle = p.raised && q.raised && p.ribbon.bundle == q.ribbon.bundle;
            const bool braid = p.braid && q.braid;
            if (!bundle && !braid && !(p.fringe && q.fringe))
                continue;
            int prev = -10;
            for (int u = 2; u < intervals - 1; u += 2) {
                float best = .2f * R;
                int v = -1;
                for (int k = 1; k < intervals; ++k) {
                    auto delta = p.source[u] - q.source[k];
                    float d = length(delta);
                    if (braid && d < .5f * R)
                        d = std::hypot(delta.y, delta.z);
                    if (d < best) {
                        v = k;
                        best = d;
                    }
                }
                if (v < 0 || u - prev < 6)
                    continue;
                Vec3f axis = braid ? Vec3f{1, 0, 0} : unit(p.n[u] + q.n[v]);
                float depth = dot(p.source[u] - q.source[v], axis);
                float distance = .085f * R;
                auto t = unit(p.source[u + 1] - p.source[u - 1]), b = unit(q.source[v + 1] - q.source[v - 1]);
                if (braid && std::abs(dot(t, b)) < .92f && std::abs(depth) > .045f * R && best < .035f * R) {
                    // Sign belongs to this crossing only; the next crossing may reverse it.
                    int sign = depth > 0 ? 1 : -1;
                    sol.crossings.push_back(
                        {p.ribbon.id, q.ribbon.id, float(u) / intervals, float(v) / intervals, axis, sign});
                    axis = axis * float(sign);
                    distance = std::min(std::abs(depth), .06f * R);
                } else {
                    if (std::abs(dot(t, b)) < .75f || best < .024f * R || std::abs(depth) > .04f * R)
                        continue;
                    axis = unit(p.source[u] - q.source[v]);
                    distance = std::min(best, distance);
                    if (bundle && u < 10 && v < 10)
                        distance = -.45f * best;
                }
                used.insert(q.color);
                prev = u;
                edges[i].push_back({j, u, v, axis, distance});
                edges[j].push_back({i, v, u, axis * (-1), distance});
            }
        }
        while (used.contains(p.color))
            ++p.color;
        colors = std::max(colors, p.color + 1);
    }
    // Colored block relaxation; project corrections into a smooth displacement
    // field while preserving measured endpoint positions and local depth order.
    for (int pass = 0; pass < 4; ++pass)
        for (int c = 0; c < colors; ++c)
            for (int j = 0; j < count; ++j) {
                auto &m = models[j];
                if (m.color != c || edges[j].empty())
                    continue;
                Line corr{};
                std::array<float, intervals + 1> weight{};
                for (auto e : edges[j]) {
                    float diff = dot(m.crest[e.i] - models[e.other].crest[e.j], e.axis);
                    float residual = e.desired < 0 ? (-e.desired - diff) : std::max(0.f, e.desired - diff);
                    if (std::abs(residual) < .001f * R)
                        continue;
                    for (int i = 1; i < intervals; ++i) {
                        float w = std::exp(-.04f * (i - e.i) * (i - e.i));
                        corr[i] = corr[i] + e.axis * (w * std::clamp(residual, -.015f * R, .015f * R));
                        weight[i] += w;
                    }
                }
                for (int i = 1; i < intervals; ++i)
                    m.crest[i] = m.crest[i] + corr[i] * (.45f * std::min(1.f, std::min(i, intervals - i) / 5.f) /
                                                         std::max(weight[i], 1.f));
            }
}
void finish(Model &m, const WlrSolution &sol, float R) {
    auto &r = m.ribbon;
    const bool blunt = r.terminal == End::blunt;
    // Vary the taper by the measured distal shoulder, not by a fixed
    // minimum width at a specified station. A rising crest tapers earlier.
    float ratio = m.width[40] / std::max(m.width[20], 1e-9f);
    const float onset = m.ahoge                      ? .47f
                        : r.terminal == End::rounded ? .61f
                        : m.fringe                   ? std::clamp(.65f + .19f * (ratio - 1.f), .52f, .77f)
                        : m.braid
                            ? .64f
                            : std::clamp(.69f + .20f * (ratio - 1.f) + .035f * std::min(2.f, r.length / R), .55f, .84f);
    for (int i = 0; i <= intervals; ++i) {
        float u = float(i) / intervals;
        if (i == intervals && !blunt) {
            r.apex = r.rim >= 0 ? at(sol.rims[r.rim], m.end.u) : m.crest[i];
            break;
        }
        float t = std::clamp((u - onset) / (1 - onset), 0.f, 1.f);
        float factor = blunt ? 1.f : std::max(.001f, 1 - t * t * (1.6f - .6f * t));
        if (r.terminal == End::rounded)
            factor = 1 - t * t;
        const float w = .5f * m.width[i] * factor;
        const auto C = m.crest[i] - m.n[i] * (m.arch[i] * factor) - m.lateral[i] * (w * m.xi[i]);
        Ring ring{C - m.lateral[i] * w, m.crest[i], C + m.lateral[i] * w, C - m.n[i] * (m.back[i] * factor)};
        if (blunt && u > .7f) {
            const auto &rim = sol.rims[r.rim];
            // Overlap the neighboring cuts along the measured rim itself.
            // Extending a straight rail past the curved lip moves the hem.
            const float lap = .12f * (m.end.hi - m.end.lo);
            auto l = at(rim, std::max(0.f, m.end.lo - lap));
            auto h = at(rim, std::min(rim.arc.back(), m.end.hi + lap));
            const auto f = at(rim, m.end.u);
            if (dot(h - l, m.lateral[i]) < 0)
                std::swap(l, h);
            auto mid = mix(l, h, .5f);
            auto n = unit(Vec3f{m.n[i].x, m.n[i].y, 0});
            auto shift = m.crest[i] - m.crest.back();
            float a = std::clamp((u - .7f) / .3f, 0.f, 1.f);
            a = a * a * (3 - 2 * a);
            Ring goal{l, f + n * (.007f * R), h, mid - n * (.014f * R)};
            for (int k = 0; k < 4; ++k)
                ring[k] = mix(ring[k], goal[k] + shift, a);
        }
        r.rings.push_back(ring);
    }
    if (blunt) {
        auto &rim = sol.rims[r.rim];
        auto &ring = r.rings.back();
        for (int j = 0; j < 3; ++j) {
            float best = INFINITY;
            for (size_t k = 1; k < rim.points.size(); ++k) {
                auto v = rim.points[k] - rim.points[k - 1], d = ring[j] - rim.points[k - 1];
                float t = std::clamp(dot(d, v) / std::max(dot(v, v), 1e-20f), 0.f, 1.f);
                best = std::min(best, length(d - v * t));
            }
            r.rim_error = std::max(r.rim_error, best / R);
        }
    }
}
} // namespace fit
WlrSolution fit_ribbons(const StructuralAnalysis &a, const WlrEvidenceGraph &g) {
    WlrSolution sol;
    for (auto &h : g.hypotheses)
        sol.visible_links += h.continuations;
    auto assignment = fit::rims(a.source, g, sol);
    std::vector<fit::Model> models;
    models.reserve(g.hypotheses.size());
    for (int i = 0; i < int(g.hypotheses.size()); ++i) {
        auto &m = models.emplace_back();
        m.end = assignment[i];
        if (!fit::prepare(m, i, a, g.hypotheses[i], sol))
            models.pop_back();
    }
    sol.fitted_candidates = unsigned(models.size());
    fit::lateral_bundles(models, a.source);
    // A wavering lateral envelope alone is not braid evidence. Require
    // repeated transverse faces on both limbs before assigning braid pods.
    if (!g.hanging.sections.empty() && !g.hanging.braided) {
        for (auto &m : models)
            if (m.braid) {
                m.braid = false;
                auto &r = m.ribbon;
                r.braid_band = -1;
                auto mid = m.sample.pos[m.sample.pos.size() / 2];
                if (g.hanging.paired && std::abs(mid.y) > .65f) {
                    r.bundle = 1000000 + int(mid.y > 0);
                    r.role = "Twintail";
                    m.raised = true;
                } else
                    r.role = m.posterior ? "Posterior" : "MainLock";
            }
    }
    fit::interactions(models, sol, a.source.cranial.skull_radius);
    for (auto &m : models) {
        fit::finish(m, sol, a.source.cranial.skull_radius);
        sol.ribbons.push_back(std::move(m.ribbon));
    }
    return sol;
}
} // namespace mtg::wlr
#endif
