#include "card_wlr.hpp"
#if defined(MTG_BUILD_CARDS_V2)
#include "card_v2_internal.hpp"
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <locale>
#include <map>
#include <numbers>
#include <numeric>
#include <queue>
#include <set>
#include <string_view>
#include <tuple>

namespace mtg::wlr {
namespace bed {
using namespace structural_math;
Vec3f lerp(Vec3f a, Vec3f b, float t) { return a + (b - a) * t; }
Vec3f center(const Ring &r) { return (r[0] + r[2]) * .5f; }
float width(const Ring &r) { return length(r[2] - r[0]); }
float angle(Vec3f a, Vec3f b) { return std::acos(std::clamp(dot(unit(a), unit(b)), -1.f, 1.f)) * 57.29578f; }
Vec3f sample(const FittedRibbon &r, float u) {
    int end = int(r.rings.size()) - 1 + int(bool(r.apex));
    float f = std::clamp(u, 0.f, 1.f) * end;
    int i = std::min(end - 1, int(f));
    return lerp(r.rings[i][1], i + 1 < int(r.rings.size()) ? r.rings[i + 1][1] : *r.apex, f - i);
}
void metrics(FittedRibbon &r, const SourceAnalysis &s, bool surface = true) {
    const float R = s.cranial.skull_radius;
    std::vector<float> arc{0}, w, errors;
    std::vector<Vec3f> pos;
    r.turn = r.spike = 0;
    for (auto &ring : r.rings) {
        pos.push_back(center(ring));
        w.push_back(width(ring));
        if (!surface)
            continue;
        auto hit = nearest_exterior(s, ring[1], .6f * R);
        errors.push_back(hit ? hit->distance / R : .6f);
    }
    if (r.apex) {
        pos.push_back(*r.apex);
        w.push_back(0);
    }
    for (int i = 1; i < int(pos.size()); ++i)
        arc.push_back(arc.back() + length(pos[i] - pos[i - 1]));
    const float peak = std::ranges::max(w);
    for (int i = 1; i + 1 < int(pos.size()); ++i) {
        auto body = arc[r.rings.size() - 1];
        if ((arc[i] >= .15f * arc.back() && arc[i] <= .85f * arc.back()) ||
            (arc[i] >= .15f * body && arc[i] <= .85f * body)) {
            float t = (arc[i] - arc[i - 1]) / std::max(1e-10f, arc[i + 1] - arc[i - 1]);
            r.spike = std::max(r.spike, std::abs(w[i] - std::lerp(w[i - 1], w[i + 1], t)) / std::max(peak, 1e-10f));
        }
        for (int k = 0; k < 4; ++k) {
            Vec3f q = i + 1 < int(r.rings.size()) ? r.rings[i + 1][k] : *r.apex;
            r.turn = std::max(r.turn, angle(r.rings[i][k] - r.rings[i - 1][k], q - r.rings[i][k]));
        }
    }
    r.length = arc.back();
    if (!surface)
        return;
    std::ranges::sort(errors);
    r.surface_error = errors[std::size_t(std::ceil(.95 * errors.size())) - 1];
}
// Discrete heat flow on each rail, with Dirichlet root and rim/apex.
// Shorten the diffusion time as the sampling interval increases.
void relax(FittedRibbon &r, float strength) {
    auto prev = r.rings;
    for (size_t i = 1; i < prev.size(); ++i) {
        if (i + 1 == prev.size() && !r.apex)
            break;
        for (int k = 0; k < 4; ++k) {
            auto end = i + 1 < prev.size() ? prev[i + 1][k] : *r.apex;
            r.rings[i][k] = lerp(prev[i][k], (prev[i - 1][k] + end) * .5f, strength);
        }
    }
}
bool condition(FittedRibbon &r, const SourceAnalysis &s, int iterations) {
    for (int pass = 0; pass <= iterations; ++pass) {
        auto test = r;
        if (protect_loft_turns(test.rings, test.apex)) {
            metrics(test, s, false);
            if (test.turn <= 27.9f && test.spike <= .149f && (test.turn <= 24.f || pass == iterations)) {
                r = std::move(test);
                return true;
            }
        }
        if (pass < iterations)
            relax(r, .39f);
    }
    return false;
}
constexpr float pi = std::numbers::pi_v<float>;

// The projection uses the same triangles as append_loft. Depth is positive
// towards the camera. Include both end caps in the coverage and collision tests.
using Slice = std::array<Vec3f, 3>;
template <class Emit> void loft_faces(const FittedRibbon &r, Emit emit) {
    for (size_t i = 1; i < r.rings.size(); ++i) {
        auto &a = r.rings[i - 1], &b = r.rings[i];
        for (int k = 0; k < 4; ++k) {
            int j = (k + 1) % 4;
            emit(Slice{a[k], a[j], b[j]});
            emit(Slice{a[k], b[j], b[k]});
        }
    }
    auto &a = r.rings.front(), &b = r.rings.back();
    if (r.apex) {
        emit(Slice{a[0], a[2], a[1]});
        emit(Slice{a[0], a[3], a[2]});
        for (int k = 0; k < 4; ++k)
            emit(Slice{b[k], b[(k + 1) % 4], *r.apex});
    } else {
        emit(Slice{a[3], a[2], a[1]});
        emit(Slice{a[3], a[1], a[0]});
        emit(Slice{b[0], b[1], b[2]});
        emit(Slice{b[0], b[2], b[3]});
    }
}

// Clip against the two open exclusion boxes. A facet whose vertices all
// lie outside a box can still cross its interior between the rails.
bool aperture_intersection(const Slice &triangle) {
    for (const auto bounds : {std::array{.10f, .84f, .10f}, std::array{-.20f, .75f, -.48f}}) {
        std::array<Vec3f, 8> polygon{}, clipped{};
        std::copy(triangle.begin(), triangle.end(), polygon.begin());
        unsigned count = 3;
        const std::array<Vec3f, 4> axes{{{1, 0, 0}, {0, 1, 0}, {0, -1, 0}, {0, 0, -1}}};
        const std::array<float, 4> planes{bounds[0], -bounds[1], -bounds[1], -bounds[2]};
        for (unsigned k = 0; k < axes.size() && count >= 3; ++k) {
            unsigned next = 0;
            for (unsigned i = 0, j = count - 1; i < count; j = i++) {
                const float u = dot(polygon[j], axes[k]) - planes[k] - 1e-6f;
                const float v = dot(polygon[i], axes[k]) - planes[k] - 1e-6f;
                if ((u >= 0) != (v >= 0))
                    clipped[next++] = lerp(polygon[j], polygon[i], u / (u - v));
                if (v >= 0)
                    clipped[next++] = polygon[i];
            }
            count = next;
            polygon = clipped;
        }
        if (count >= 3)
            return true;
    }
    return false;
}

// BODY may follow a measured lock into the conservative BASE exclusion
// prism (for example an authored long fringe). It may not bridge a hole
// through that prism without a continuous exterior witness.
bool supported_aperture(const FittedRibbon &r, const SourceAnalysis &s) {
    const auto O = s.cranial.head_center;
    const float R = s.cranial.skull_radius;
    auto check = [&](auto &&self, Slice f, unsigned depth) -> bool {
        const auto p = (f[0] + f[1] + f[2]) * (1.f / 3);
        const float span = std::max({length(f[0] - p), length(f[1] - p), length(f[2] - p)});
        const auto u = (p - O) * (1 / R);
        const float pad = span / R;
        const bool face = u.x + pad > .10f && std::abs(u.y) < .84f + pad && u.z - pad < .10f;
        const bool neck = u.x + pad > -.20f && std::abs(u.y) < .75f + pad && u.z - pad < -.48f;
        if (!face && !neck)
            return true;
        constexpr float witness_limit = .115f;
        if (pad < witness_limit && has_exterior_within(s, p, (witness_limit - pad) * R))
            return true;
        if (depth == 5) {
            for (auto &v : f)
                v = (v - O) * (1 / R);
            return !aperture_intersection(f);
        }
        const auto [a, b, c] = f;
        const auto ab = (a + b) * .5f, bc = (b + c) * .5f, ca = (c + a) * .5f;
        return self(self, {a, ab, ca}, depth + 1) && self(self, {b, bc, ab}, depth + 1) &&
               self(self, {c, ca, bc}, depth + 1) && self(self, {ab, bc, ca}, depth + 1);
    };
    bool clear = true;
    loft_faces(r, [&](Slice f) {
        if (clear && (!check(check, f, 0) || (s.explicit_head &&
                loft_barrier_touch(f, s.explicit_head->mesh, s.explicit_head->bvh, .001f * R))))
            clear = false;
    });
    return clear;
}

struct CoverView {
    struct Plane {
        double x, y, d;
        double at(Vec3f p) const { return x * p.x + y * p.y + d; }
    };
    struct Occluder {
        std::array<Plane, 3> edges;
        Plane depth;
    };
    Vec3f eye, side, up;
    std::vector<Occluder> faces;
    std::map<std::pair<int, int>, std::vector<int>> bins;

    explicit CoverView(Vec3f direction) : eye(unit(direction)), side(unit(cross(std::abs(eye.z) > .99f ? Vec3f{0, 1, 0} : Vec3f{0, 0, 1}, eye))), up(cross(eye, side)) {}
    Slice projected(Slice q) const {
        for (auto &p : q)
            p = {dot(p, side), dot(p, up), dot(p, eye)};
        if (cross(q[1] - q[0], q[2] - q[0]).z < 0)
            std::swap(q[1], q[2]);
        return q;
    }
    static Plane depth_plane(const Slice &p) {
        const auto n = cross(p[1] - p[0], p[2] - p[0]);
        const double x = -double(n.x) / n.z, y = -double(n.y) / n.z;
        return {x, y, p[0].z - x * p[0].x - y * p[0].y};
    }
    template <class Visit> static void cells(const Slice &p, Visit visit) {
        auto bin = [](float x) { return int(std::floor(5 * x)); };
        for (int y = bin(std::min({p[0].y, p[1].y, p[2].y})); y <= bin(std::max({p[0].y, p[1].y, p[2].y})); ++y)
            for (int x = bin(std::min({p[0].x, p[1].x, p[2].x})); x <= bin(std::max({p[0].x, p[1].x, p[2].x})); ++x)
                visit(std::pair{x, y});
    }
    void add(Slice q) {
        auto p = projected(q);
        if (cross(p[1] - p[0], p[2] - p[0]).z <= 1e-9f)
            return;
        Occluder f;
        for (int k = 0; k < 3; ++k) {
            auto a = p[k], b = p[(k + 1) % 3];
            double x = double(a.y) - b.y, y = double(b.x) - a.x;
            f.edges[k] = {x, y, -x * a.x - y * a.y};
        }
        f.depth = depth_plane(p);
        cells(p, [&](auto key) { bins[key].push_back(int(faces.size())); });
        faces.push_back(f);
    }
    std::optional<float> depth_at(Vec3f q) const {
        auto x = Vec3f{dot(q, side), dot(q, up), 0};
        const auto key = std::pair{int(std::floor(5 * x.x)), int(std::floor(5 * x.y))};
        auto it = bins.find(key);
        if (it == bins.end())
            return std::nullopt;
        float depth = -INFINITY;
        for (int id : it->second) {
            const auto &f = faces[id];
            if (std::ranges::all_of(f.edges, [&](auto e) { return e.at(x) >= -1e-8; }))
                depth = std::max(depth, float(f.depth.at(x)));
        }
        if (std::isfinite(depth))
            return depth;
        return std::nullopt;
    }
    bool covers(Vec3f q, float recess, float protrusion) const {
        auto x = Vec3f{dot(q, side), dot(q, up), dot(q, eye)};
        auto key = std::pair{int(std::floor(5 * x.x)), int(std::floor(5 * x.y))};
        auto it = bins.find(key);
        if (it == bins.end())
            return false;
        for (int id : it->second) {
            const auto &face = faces[id];
            const auto d = face.depth.at(x) - x.z;
            if (d >= -recess && d <= protrusion && std::ranges::all_of(face.edges, [&](auto e) { return e.at(x) >= -1e-8; }))
                return true;
        }
        return false;
    }
};

struct SupportFit {
    const SourceAnalysis &s;
    const float R;
    const Vec3f O;
    explicit SupportFit(const SourceAnalysis &source) : s(source), R(s.cranial.skull_radius), O(s.cranial.head_center) {}
    Slice normalized(Slice q) const {
        for (auto &p : q)
            p = (p - O) * (1 / R);
        return q;
    }
    bool aperture(Vec3f q) const {
        return coverage_aperture((q - O) * (1 / R));
    }
    bool clear(Slice face, int depth = 0, bool forehead = false) const {
        auto p = (face[0] + face[1] + face[2]) * (1.f / 3);
        float radius = 0;
        for (auto q : face)
            radius = std::max(radius, length(q - p));
        const auto u = (p - O) * (1 / R);
        const float r = radius / R;
        if (aperture(p) && (!forehead || u.x < .38f || u.z < -.28f))
            return false;
        bool safe = !(u.x + r > .1f && std::abs(u.y) < .84f + r && u.z - r < .10f) &&
                    !(u.z - r < -.48f && u.x + r > -.2f && std::abs(u.y) < .75f + r);
        const float witness = (safe ? .15f : .104f) * R;
        if ((safe || forehead) && radius < witness &&
            available_solid_room(s, p, radius + .001f * R, .001f * R) > 0 &&
            has_exterior_within(s, p, witness - radius))
            return true;
        if (depth >= 4)
            return false;
        const auto [a, b, c] = face;
        auto ab = (a + b) * .5f, bc = (b + c) * .5f, ca = (c + a) * .5f;
        return clear({a, ab, ca}, depth + 1) && clear({b, bc, ab}, depth + 1) &&
               clear({c, ca, bc}, depth + 1) && clear({ab, bc, ca}, depth + 1);
    }


};

FittedRibbon level(const FittedRibbon &src, int n) {
    FittedRibbon r = src;
    r.rings.clear();
    const int count = n + int(bool(src.apex));
    for (int i = 0; i < n; ++i) {
        float x = float(i) * (src.rings.size() - 1 + int(bool(src.apex))) / (count - 1);
        int j = std::min(int(x), int(src.rings.size() - 2));
        Ring ring;
        for (int k = 0; k < 4; ++k)
            ring[k] = lerp(src.rings[j][k], src.rings[j + 1][k], x - j);
        r.rings.push_back(ring);
    }
    return r;
}
// Sample a supported path at approximately uniform physical intervals. The
// parallel-transported lateral axis follows the surface without rail snapping.
void sweep_path(FittedRibbon &r, std::span<const Vec3f> points, std::span<const Vec3f> normals,
                std::span<const float> widths, float R) {
    if (points.size() < 2)
        return;
    std::vector<float> arc(points.size());
    for (size_t i = 1; i < points.size(); ++i)
        arc[i] = arc[i - 1] + length(points[i] - points[i - 1]);
    if (arc.back() <= .08f * R)
        return;
    const int count = std::clamp(int(std::ceil(arc.back() / (.095f * R))), 8, 84);
    auto section = [&](float d) {
        size_t j = size_t(std::lower_bound(arc.begin() + 1, arc.end(), d) - arc.begin());
        j = std::min(j, arc.size() - 1);
        float t = (d - arc[j - 1]) / std::max(arc[j] - arc[j - 1], 1e-8f * R);
        return std::tuple{lerp(points[j - 1], points[j], t), unit(lerp(normals[j - 1], normals[j], t)),
                          std::lerp(widths[j - 1], widths[j], t)};
    };
    Vec3f previous{}, side{};
    const float step = arc.back() / count;
    for (int i = 0; i < count; ++i) {
        auto [p, n, w] = section(i * step);
        auto t = unit(std::get<0>(section(std::min(arc.back(), (i + 1) * step))) -
                      std::get<0>(section(std::max(0.f, (i - 1) * step))));
        auto measured = unit(cross(t, n));
        if (length(measured) < .9f && !i)
            return;
        if (i) {
            side = unit(transport_section(side, previous, t));
            if (dot(side, measured) > .25f)
                side = unit(side * .8f + measured * .2f);
        } else
            side = measured;
        previous = t;
        n = unit(cross(side, t));
        r.rings.push_back({p - side * (.5f * w), p + n * (.15f * w),
                           p + side * (.5f * w), p - n * (.08f * w)});
    }
    r.apex = points.back();
}

bool extend_to_root(FittedRibbon &r, const StructuralAnalysis &a) {
    const auto &s = a.source;
    const float R = s.cranial.skull_radius;
    const auto entry = center(r.rings.front());
    const auto direction = unit(center(r.rings[1]) - entry);
    const auto normal = unit(r.rings.front()[1] - r.rings.front()[3]);
    auto append = [&](FittedRibbon &trial, const RootRoute &route) {
        std::vector<Vec3f> points, normals;
        std::vector<float> widths;
        float w = width(r.rings.front());
        for (const auto ref : route.stations) {
            auto p = surface_position(s, ref);
            auto n = s.faces[ref.face].normal;
            auto distance = length(p - entry);
            if (distance < .07f * R)
                continue;
            if (!points.empty() && length(points.back() - p) < .03f * R)
                continue;
            points.push_back(p - n * (std::min(w * .12f, .044f * R)));
            normals.push_back(n);
            widths.push_back(w);
        }
        if (points.size() < 3 || length(points.back() - entry) > .24f * R ||
            dot(unit(entry - points.back()), direction) < -.22f || crosses_cavity(s, points.back(), entry))
            return false;
        // Filter triangle-center zigzags without modifying the measured distal arc.
        for (int pass = 0; pass < 3; ++pass) {
            auto previous = points;
            for (size_t i = 1; i + 1 < points.size(); ++i)
                points[i] = previous[i] * .5f + (previous[i - 1] + previous[i + 1]) * .25f;
        }
        float arc = 0;
        for (size_t i = 0; i < points.size(); ++i) {
            if (i)
                arc += length(points[i] - points[i - 1]);
            const float u = std::clamp(arc / (.34f * R), 0.f, 1.f);
            widths[i] *= std::lerp(.14f, 1.f, u * u * (3 - 2 * u));
        }
        for (auto &ring : r.rings) {
            points.push_back(center(ring));
            normals.push_back(unit(ring[1] - ring[3]));
            widths.push_back(width(ring));
        }
        points.push_back(*r.apex);
        normals.push_back(normals.back());
        widths.push_back(0);
        trial.rings.clear();
        trial.apex.reset();
        sweep_path(trial, points, normals, widths, R);
        if (!trial.apex || !condition(trial, s, 20))
            return false;
        auto last = center(trial.rings.front());
        for (auto &ring : trial.rings) {
            auto next = center(ring);
            if (crosses_cavity(s, last, next) || !has_exterior_within(s, next, .24f * R))
                return false;
            last = next;
        }
        trial.root_state = route.root;
        trial.root_extension = (trial.length - r.length) / R;
        return true;
    };
    // Probe both the measured shoulder and its immediate upstream flank.
    const auto lateral = unit(r.rings.front()[2] - r.rings.front()[0]);
    for (auto offset : {Vec3f{}, direction * -.09f, direction * -.17f, lateral * .09f, lateral * -.09f}) {
        auto hit = nearest_exterior(s, entry + offset * R, .21f * R, {normal, .1f});
        if (!hit)
            continue;
        auto trial = r;
        auto route = trace_attachment(a, hit->ref);
        if (route.root != Endpoint::Unresolved && append(trial, route)) {
            r = std::move(trial);
            return true;
        }
    }
    return false;
}

// Measure holes on the source, independently of whether two output rails
// happen to be close. Use an exterior normal's best view to test local depth.
using Bin = std::array<int, 3>;
struct CoverageDemand {
    struct Cell {
        SurfaceRef ref;
        Vec3f p;
        int view;
        float area;
        float min_depth{-INFINITY};
        bool covered{};
        bool surface_depth{};
    };
    const SourceAnalysis &s;
    const float R;
    const Vec3f O;
    const SupportFit safety;
    std::vector<CoverView> views;
    size_t cranial_view_start{};
    CanonicalMesh hero_shell, bed_shell;
    TriangleBvh hero_bvh, bed_bvh;
    std::vector<Cell> cells;

    explicit CoverageDemand(const SourceAnalysis &source)
        : s(source), R(s.cranial.skull_radius), O(s.cranial.head_center), safety(s) {
        for (int i = 0; i < 8; ++i) {
            float t = i * pi / 4;
            views.emplace_back(Vec3f{std::cos(t), std::sin(t), .10f});
            views.emplace_back(Vec3f{std::cos(t), std::sin(t), .95f});
        }
        std::map<std::pair<Bin, int>, Cell> grid;
        for (int f = 0; f < int(s.faces.size()); ++f) {
            const auto &face = s.faces[f];
            if (face.classification != FaceClass::exterior)
                continue;
            auto p = surface_position(s, {f, {1.f / 3, 1.f / 3, 1.f / 3}});
            auto q = (p - O) * (1 / R);
            auto bin = [](float x) { return int(std::floor(x / .095f)); };
            int view = int(std::ranges::max_element(views, {}, [&](auto &v) { return dot(v.eye, face.normal); }) - views.begin());
            if (dot(views[view].eye, face.normal) < .37f)
                continue;
            // Ignore samples hidden by another part of the original hair shell.
            // Keep silhouettes and long free hair in the diagnostic domain.
            auto hit = ray_cast(s.mesh, s.exterior_bvh, p + views[view].eye * (.014f * R), views[view].eye, 18 * R, f);
            if (hit)
                continue;
            auto key = std::pair{Bin{bin(q.x), bin(q.y), bin(q.z)}, view};
            auto [it, fresh] = grid.try_emplace(key, Cell{{f, {1.f / 3, 1.f / 3, 1.f / 3}}, q, view, 0});
            it->second.area += .5f * face.twice_area / (R * R);
        }
        for (auto &[key, cell] : grid)
            cells.push_back(cell);
        cranial_view_start = views.size();
        // Sample the supported cranial silhouette independently of source triangle density.
        for (Vec3f eye : std::array<Vec3f, 5>{{{-1, 0, 0}, {1, 0, 0}, {0, 1, 0}, {0, -1, 0}, {0, 0, 1}}}) {
            const int id = int(views.size());
            const auto &view = views.emplace_back(eye);
            for (int j = -19; j <= 19; ++j)
                for (int i = -19; i <= 19; ++i) {
                    const float x = .05f * i, y = .05f * j;
                    const float dome = .95f * .95f - x * x - y * y;
                    if (dome <= 0)
                        continue;
                    const auto plane = view.side * x + view.up * y;
                    const float depth = std::sqrt(dome) - .045f;
                    auto hit = ray_cast(s.mesh, s.exterior_bvh, O + (plane + eye * 12.f) * R,
                                        eye * -1.f, (12.f - depth) * R);
                    if (!hit)
                        continue;
                    const auto p = (hit->position - O) * (1 / R);
                    cells.push_back({hit->ref, p, id, .009f, depth, false, true});
                    // Retain the near-silhouette samples used by the original
                    // three-radius crop, alongside the full cranial disk.
                    if (dot(p, eye) >= 3.f * depth)
                        cells.push_back({hit->ref, p, id, .009f, 3.f * depth});
                }
        }
    }
    void add(const FittedRibbon &r, bool hero = false) {
        loft_faces(r, [&](Slice f) {
            const auto q = safety.normalized(f);
            for (auto &v : views)
                v.add(q);
            auto &shell = hero ? hero_shell : bed_shell;
            auto i = VertexId(shell.vertices.size());
            shell.triangles.push_back({i, i + 1, i + 2});
            shell.vertices.insert(shell.vertices.end(), f.begin(), f.end());
        });
    }
    void index_layer(bool hero) {
        const auto &shell = hero ? hero_shell : bed_shell;
        std::vector<FaceId> ids(shell.triangles.size());
        std::iota(ids.begin(), ids.end(), 0);
        if (!ids.empty())
            (hero ? hero_bvh : bed_bvh) = build_sah_bvh(shell, ids);
    }
    bool covers(const Cell &c, const CoverView &v) const {
        if (std::isfinite(c.min_depth))
            return v.covers(c.p, dot(c.p, v.eye) - c.min_depth, INFINITY);
        return v.covers(c.p, .18f, .25f);
    }
    void update() {
        for (auto &c : cells)
            if (!c.covered)
                c.covered = covers(c, views[c.view]);
    }
    bool clear(const FittedRibbon &r, WlrSolution &sol, bool forehead = false) const {
        bool ok = true;
        loft_faces(r, [&](Slice f) {
            if (ok && (!safety.clear(f, 0, forehead) || loft_barrier_touch(f, s.mesh, s.cavity_barrier_bvh, .001f * R))) {
                ++sol.bed_clearance_rejections;
                ok = false;
            }
            if (ok && (loft_layer_conflict(f, hero_shell, hero_bvh, .0012f * R) ||
                       loft_layer_conflict(f, bed_shell, bed_bvh, .0012f * R))) {
                ++sol.bed_collision_rejections;
                ok = false;
            }
        });
        return ok;
    }
};

constexpr float min_bed_length_R = .90f;
constexpr size_t bed_limit = 33;

FittedRibbon fit_bed(const StructuralAnalysis &a, const RootRoute &route, const CoverageDemand &demand,
                     float w, float depth, float bank, bool forehead = false) {
    const auto &s = a.source;
    const float R = demand.R;
    if (route.stations.size() < 3)
        return {};
    auto excluded = [&](Vec3f p) {
        return demand.safety.aperture(p) && (!forehead || (p.z - demand.O.z) / R < -.28f);
    };
    std::vector<Vec3f> points, normals;
    std::vector<float> arc{0};
    for (auto ref : route.stations) {
        auto p = surface_position(s, ref);
        if (excluded(p))
            return {};
        if (!points.empty()) {
            const float step = length(p - points.back());
            if (step < .006f * R)
                continue;
            arc.push_back(arc.back() + step);
        }
        points.push_back(p);
        normals.push_back(s.faces[ref.face].normal);
    }
    if (arc.back() < min_bed_length_R * R)
        return {};
    // Smooth the guide before measuring the cross-section on its own source sheet.
    for (int pass = 0; pass < 4; ++pass) {
        const auto prev = points, prev_n = normals;
        for (size_t i = 1; i + 1 < points.size(); ++i) {
            points[i] = (prev[i - 1] + prev[i + 1]) * .25f + prev[i] * .5f;
            normals[i] = unit((prev_n[i - 1] + prev_n[i + 1]) * .25f + prev_n[i] * .5f);
        }
    }
    const int count = std::clamp(int(std::ceil(arc.back() / (.20f * R))), 7, 30);
    auto section = [&](int i) {
        const float d = arc.back() * i / count;
        const auto j = std::min(size_t(std::lower_bound(arc.begin() + 1, arc.end(), d) - arc.begin()), arc.size() - 1);
        const float t = (d - arc[j - 1]) / (arc[j] - arc[j - 1]);
        return std::pair{lerp(points[j - 1], points[j], t), unit(lerp(normals[j - 1], normals[j], t))};
    };
    auto supported = [&](Vec3f p, Vec3f n, float inset) -> std::optional<Vec3f> {
        auto hit = nearest_exterior(s, p, .126f * R, {n, .30f});
        if (!hit || excluded(hit->position) || crosses_cavity(s, p, hit->position) ||
            crosses_part(s, p, hit->position))
            return std::nullopt;
        p = hit->position;
        float required = -.008f;
        const auto roof = ray_cast(demand.hero_shell, demand.hero_bvh, p + n * (.14f * R), n * -1.f, .22f * R);
        if (roof && dot(roof->normal, n) > .35f)
            required = std::max(required, roof->distance / R - .14f + .015f);
        for (float recess = std::max(inset, required);;) {
            const auto q = p - n * (recess * R);
            if (!excluded(q) && available_solid_room(s, q, .010f * R, .001f * R) > 0)
                return q;
            if (recess <= required + 1e-5f)
                break;
            recess = std::max(required, recess - .008f);
        }
        return std::nullopt;
    };
    FittedRibbon r;
    r.root_state = route.root;
    r.terminal_state = Endpoint::CoverageTip;
    r.role = forehead ? "FringeUnderlap" : "InnerCoverage";
    Vec3f last_side{};
    for (int i = 0; i <= count; ++i) {
        const auto [p, n] = section(i);
        const auto t = unit(section(std::min(count, i + 1)).first - section(std::max(0, i - 1)).first);
        auto side = unit(cross(t, n));
        if (length(side) < .9f || (i && dot(last_side, side) < -.2f))
            return {};
        last_side = side;
        auto mid = supported(p, n, depth);
        if (!mid)
            return {};
        if (i == count) {
            r.apex = *mid;
            break;
        }
        const float u = float(i) / count;
        const float half = .5f * w * R * std::min(1.f, .40f + 4.f * u) * std::min(1.f, (1.f - u) / .22f);
        auto edge = [&](float sign) -> std::optional<Vec3f> {
            for (float factor : {1.f, .78f, .55f, .32f}) {
                const auto q = p + side * (sign * half * factor);
                auto e = supported(q, n, depth + sign * bank);
                if (e && sign * dot(*e - *mid, side) > .20f * half * factor &&
                    !crosses_part(s, *mid, *e) && !crosses_cavity(s, *mid, *e))
                    return *e - t * (dot(*e - *mid, t) * .80f);
            }
            return std::nullopt;
        };
        auto left = edge(-1), right = edge(1);
        if (!left || !right)
            return {};
        const float thickness = std::min(.006f * R, .12f * length(*right - *left));
        const auto chord = (*left + *right) * .5f;
        // Keep the visible ridge above the transverse chord and the back below it.
        const auto crest = *mid + n * std::max(thickness, dot(chord - *mid, n) + thickness);
        r.rings.push_back({*left, crest, *right, chord - n * (thickness * .54f)});
    }
    // Coverage cards use a thin diamond and follow the crown's curvature. Relax noisy
    // stations without changing the support endpoints, then validate the entire loft.
    relax(r, .43f);
    relax(r, .40f);
    relax(r, .30f);
    {
        const auto ring_count = r.rings.size();
        std::vector<float> recess(ring_count + 1);
        auto roof_gap = [&](Vec3f p, Vec3f n) {
            const auto radial = (p - demand.O) * (1 / R);
            if (radial.z < .30f || length(radial) > 1.77f)
                return 0.f;
            const auto roof = ray_cast(demand.hero_shell, demand.hero_bvh, p + n * (.075f * R), n * -1.f, .137f * R);
            if (!roof || dot(roof->normal, n) < .5f)
                return 0.f;
            return std::max(0.f, roof->distance - .065f * R);
        };
        for (size_t i = 0; i < ring_count; ++i) {
            const auto &ring = r.rings[i];
            const auto n = unit(ring[1] - ring[3]);
            for (auto p : {ring[0], lerp(ring[0], ring[1], .5f), ring[1], lerp(ring[1], ring[2], .5f), ring[2]})
                recess[i] = std::max(recess[i], roof_gap(p, n));
        }
        recess.back() = roof_gap(*r.apex, normals.back());
        // Propagate the required depth into neighboring rows without reducing it
        // under the overlap. The loft verifier checks the new triangles afterward.
        for (size_t i = 1; i < recess.size(); ++i)
            recess[i] = std::max(recess[i], recess[i - 1] - .022f * R);
        for (size_t i = recess.size() - 1; i > 0; --i)
            recess[i - 1] = std::max(recess[i - 1], recess[i] - .022f * R);
        for (size_t i = 0; i < ring_count; ++i) {
            auto &ring = r.rings[i];
            const auto n = unit(ring[1] - ring[3]);
            for (auto &p : ring)
                p = p - n * recess[i];
        }
        *r.apex = *r.apex - normals.back() * recess.back();
    }
    if (!protect_loft_turns(r.rings, r.apex))
        return {};
    metrics(r, s, false);
    float peak = 0;
    for (const auto &ring : r.rings)
        peak = std::max(peak, width(ring));
    if (r.length < min_bed_length_R * R || peak < .25f * R)
        return {};
    if (forehead && !supported_aperture(r, s))
        return {};
    return r;
}

// A longitude strip by itself necessarily leaves a gap between neighboring
// roots near the pole. Build the hair-bearing scalp once, sharing every edge
// across longitudes, and reserve its triangles before selecting adornments.
ScalpShell scalp_shell(const SourceAnalysis &s, int budget) {
    ScalpShell shell;
    if (budget < 1600)
        return shell;
    const auto &head = s.cranial;
    const auto O = head.head_center;
    const float R = head.skull_radius;
    const unsigned sectors = budget >= 8000 ? 64 : 40;
    const unsigned layers = budget >= 8000 ? 17 : 10;
    shell.sectors = sectors;
    std::vector<float> hem(sectors);
    auto radial = [&](float theta, unsigned k) {
        float phi = 2.f * pi * k / sectors;
        return Vec3f{std::sin(theta) * std::cos(phi), std::sin(theta) * std::sin(phi), std::cos(theta)};
    };
    auto hair_hit = [&](Vec3f dir) {
        return ray_cast(s.mesh, s.exterior_bvh, O + dir * (3.f * R), dir * -1.f, 2.1f * R);
    };
    for (unsigned k = 0; k < sectors; ++k) {
        const auto horizontal = radial(pi * .5f, k);
        // The frontal hairline stays above the eye exclusion. Behind the ears,
        // descend only while the source continues to support the nape.
        const float front = std::clamp((horizontal.x + .24f) / .55f, 0.f, 1.f);
        const float limit = std::lerp(2.16f, 1.417f, front);
        hem[k] = std::min(limit, 1.16f);
        for (float angle = 1.20f; angle <= limit + .001f; angle += .035f) {
            auto hit = hair_hit(radial(angle, k));
            if (!hit)
                break;
            hem[k] = angle;
        }
    }
    for (int pass = 0; pass < 3; ++pass) {
        const auto prev = hem;
        for (unsigned k = 0; k < sectors; ++k)
            hem[k] = std::min(prev[k], .5f * prev[k] + .25f * (prev[(k + sectors - 1) % sectors] + prev[(k + 1) % sectors]));
    }
    std::vector<Vec3f> dirs{{0, 0, 1}};
    for (unsigned row = 1; row <= layers; ++row)
        for (unsigned k = 0; k < sectors; ++k)
            dirs.push_back(radial(hem[k] * row / layers, k));
    std::vector<float> radius(dirs.size()), floor(dirs.size(), .960f);
    for (unsigned i = 0; i < dirs.size(); ++i) {
        const auto d = dirs[i];
        auto hit = hair_hit(d);
        const float evidence = hit ? dot(hit->position - O, d) / R : .995f;
        if (s.explicit_head) {
            const auto &mesh = *s.explicit_head;
            if (auto skin = ray_cast(mesh.mesh, mesh.bvh, O + d * (3.f * R), d * -1.f, 3.f * R))
                floor[i] = std::max(floor[i], dot(skin->position - O, d) / R + .012f);
        }
        radius[i] = std::max(floor[i], std::min(evidence - .047f, 1.012f));
        shell.witnesses.push_back(hit ? hit->ref : SurfaceRef{invalid_id, {}});
    }
    auto vertex = [&](unsigned row, unsigned k) { return 1 + (row - 1) * sectors + k % sectors; };
    for (int pass = 0; pass < 5; ++pass) {
        auto prev = radius;
        for (unsigned row = 1; row <= layers; ++row)
            for (unsigned k = 0; k < sectors; ++k) {
                auto v = vertex(row, k);
                auto up = row == 1 ? 0 : vertex(row - 1, k);
                auto down = row == layers ? v : vertex(row + 1, k);
                radius[v] = std::max(floor[v], .5f * prev[v] + .125f *
                    (prev[up] + prev[down] + prev[vertex(row, k + sectors - 1)] + prev[vertex(row, k + 1)]));
            }
        radius[0] = std::max(floor[0], .5f * prev[0] + .5f *
            std::accumulate(prev.begin() + 1, prev.begin() + 1 + sectors, 0.f) / sectors);
    }
    for (unsigned i = 0; i < dirs.size(); ++i)
        shell.points.push_back(O + dirs[i] * (radius[i] * R));
    for (unsigned k = 0; k < sectors; ++k) {
        shell.faces.push_back({0, vertex(1, k), vertex(1, k + 1)});
        for (unsigned row = 1; row < layers; ++row) {
            auto a = vertex(row, k), b = vertex(row + 1, k);
            auto c = vertex(row + 1, k + 1), d = vertex(row, k + 1);
            shell.faces.push_back({a, b, c});
            shell.faces.push_back({a, c, d});
        }
    }
    for (const auto &face : shell.faces) {
        const Slice triangle{shell.points[face[0]], shell.points[face[1]], shell.points[face[2]]};
        if (aperture_intersection(SupportFit(s).normalized(triangle)) ||
            (s.explicit_head && loft_barrier_touch(triangle, s.explicit_head->mesh, s.explicit_head->bvh, .001f * R)))
            return {};
    }
    return shell;
}

// Grow a continuous proximal arch into the crown while holding the original
// shoulder and the entire distal course fixed. The liner gives the arch a depth
// datum in places where the closest source triangle belongs to a raised lock.
class CrownArches {
    const SourceAnalysis &s;
    const Vec3f O;
    const float R;
    CanonicalMesh liner;
    TriangleBvh liner_bvh;

    float surface_z(Vec3f q) const {
        if (auto hit = ray_cast(liner, liner_bvh, O + Vec3f{q.x, q.y, 2.f} * R,
                                {0, 0, -1}, 1.65f * R))
            return (hit->position.z - O.z) / R;
        return std::sqrt(std::max(.18f, 1.f - q.x * q.x - q.y * q.y));
    }

public:
    CrownArches(const SourceAnalysis &source, const ScalpShell &shell)
        : s(source), O(s.cranial.head_center), R(s.cranial.skull_radius) {
        liner.vertices = shell.points;
        for (auto f : shell.faces)
            liner.triangles.push_back({VertexId(f[0]), VertexId(f[1]), VertexId(f[2])});
        std::vector<FaceId> ids(shell.faces.size());
        std::iota(ids.begin(), ids.end(), 0);
        liner_bvh = build_sah_bvh(liner, ids);
    }

    // A low, tapered course for a sector with no admissible extended root.
    FittedRibbon lap(float phi) const {
        FittedRibbon r;
        r.role = "CrownUnderlap";
        r.root_state = Endpoint::CrownRoot;
        r.terminal_state = Endpoint::CoverageTip;
        const Vec3f radial{std::cos(phi), std::sin(phi), 0};
        const Vec3f across{-radial.y, radial.x, 0};
        constexpr int count = 13;
        for (int i = 0; i <= count; ++i) {
            const float u = float(i) / count;
            const float theta = std::lerp(-.145f, 1.005f, u);
            const auto c = radial * std::sin(theta) + across * (.072f * std::sin(pi * u));
            auto loft_point = [&](float side, float lift) {
                auto q = c + across * side;
                q.z = surface_z(q) + lift;
                return O + q * R;
            };
            if (i == count) {
                r.apex = loft_point(0, -.012f);
                break;
            }
            const float taper = std::min({1.f, .07f + 5.8f * u, (1.f - u) * 5.3f});
            const float w = .230f * taper;
            const float lift = .033f * std::min({1.f, u * 7.f, (1.f - u) * 3.9f});
            const auto left = loft_point(-w, lift), right = loft_point(w, lift);
            const auto back = (left + right) * .5f - Vec3f{0, 0, .009f * taper * R};
            r.rings.push_back({left, loft_point(0, lift + .018f * taper), right, back});
            // The liner supports the proximal arch. The shoulder must still
            // follow the source scalp where it tucks into the adjacent layers.
            if (i == count - 2 && !has_exterior_within(s, r.rings.back()[1], .39f * R))
                return {};
        }
        if (!protect_loft_turns(r.rings, r.apex) || !supported_aperture(r, s))
            return {};
        metrics(r, s, false);
        return r;
    }

    bool extend(FittedRibbon &r, float reach, bool inner, int remaining) const {
        const auto &root = r.rings.front();
        const auto entry = (center(root) - O) * (1 / R);
        const auto n = unit(root[1] - root[3]);
        const auto original_side = unit(root[2] - root[0]);
        const float radius = std::hypot(entry.x, entry.y);
        if (entry.z < .62f || radius < .075f || radius > 1.19f || dot(n, unit(entry)) < .04f)
            return false;
        const auto along = unit(center(r.rings[1]) - center(root));
        const auto outward = unit(Vec3f{entry.x, entry.y, 0});
        const auto turn = Vec3f{-outward.y, outward.x, 0};
        auto target = outward * (radius * (1.f - reach) - .075f * reach) + turn * (.042f * reach);
        const bool part = r.root_state == Endpoint::PartRoot && s.parting.split();
        if (part) {
            const auto world = O + target * R;
            const float part_shift = s.parting.distance(world) / R;
            target.y -= std::clamp(part_shift, -.16f, .16f) * reach;
        }
        const auto shoulder = Vec3f{entry.x, entry.y, 0};
        const float span = length(shoulder - target);
        auto tangent = unit(Vec3f{along.x, along.y, 0});
        const auto approach = unit(shoulder - target);
        if (dot(tangent, approach) < .32f)
            tangent = unit(lerp(approach, tangent, .34f));
        const auto guide = shoulder - tangent * (span * .30f);
        const auto lead = lerp(target, guide, .38f);
        const float root_width = width(root) / R;
        const float entry_offset = entry.z - surface_z(entry);
        const int count = std::clamp(int(std::ceil(span / .105f)), 2, 9);
        if (count * 8 > remaining)
            return false;
        auto smooth = [](float v) { return v * v * (3.f - 2.f * v); };
        auto position = [&](float u) {
            const auto q = lerp(lerp(lerp(target, lead, u), lerp(lead, guide, u), u),
                                lerp(lerp(lead, guide, u), lerp(guide, shoulder, u), u), u);
            const float crown_lift = inner ? .024f : .047f;
            // Sink the narrow end into the liner and fade out the lift at the join.
            const float lift = std::lerp(-.002f, crown_lift, smooth(std::min(u * 5.f, 1.f)));
            const float rise = entry_offset > .10f ? smooth(std::clamp((u - .38f) / .62f, 0.f, 1.f)) : smooth(u);
            return Vec3f{q.x, q.y, surface_z(q) + std::lerp(lift, entry_offset, rise)};
        };
        FittedRibbon trial = r;
        trial.rings.clear();
        for (int j = 0; j < count; ++j) {
            const float u = float(j) / count;
            const auto q = position(u);
            const auto t = unit(position(std::min(1.f, u + .02f)) - position(std::max(0.f, u - .02f)));
            auto side = unit(cross(t, unit(q)));
            if (dot(side, original_side) < 0)
                side = side * -1.f;
            const float join = smooth(u);
            side = unit(lerp(side, original_side, join));
            auto normal = unit(cross(side, t));
            if (dot(normal, q) < 0)
                normal = normal * -1.f;
            const float spread = std::min(.37f, std::max(root_width, span * .53f));
            const float fan = std::lerp(.012f, spread, smooth(std::min(u * 2.5f, 1.f)));
            const float w = std::lerp(fan, root_width, join);
            const auto c = O + q * R;
            auto profile = [&](int k, Vec3f offset) {
                return c + lerp(offset * R, root[k] - center(root), join);
            };
            trial.rings.push_back({profile(0, side * (-.5f * w)), profile(1, normal * (.10f * w)),
                                   profile(2, side * (.5f * w)), profile(3, normal * (-.045f * w))});
        }
        trial.rings.insert(trial.rings.end(), r.rings.begin(), r.rings.end());
        // Ease only the new arch; preserve measured rims and contact triangles.
        for (int pass = 0; pass < 4; ++pass) {
            const auto prev = trial.rings;
            for (int i = 1; i < count; ++i)
                for (int k = 0; k < 4; ++k)
                    trial.rings[i][k] = lerp(prev[i][k], (prev[i - 1][k] + prev[i + 1][k]) * .5f, .30f);
        }
        if (!protect_loft_turns(trial.rings, trial.apex) ||
            !supported_aperture(trial, s))
            return false;
        trial.root_state = part ? Endpoint::PartRoot : Endpoint::CrownRoot;
        trial.parent = invalid_id;
        trial.contact_gap = -1.f;
        metrics(trial, s, false);
        trial.root_extension += (trial.length - r.length) / R;
        r = std::move(trial);
        return true;
    }
};

void finish_crown(const SourceAnalysis &s, WlrSolution &sol, bool inner) {
    if (sol.scalp.faces.empty())
        return;
    const CrownArches crown(s, sol.scalp);
    std::array<int, 20> sectors{};
    const auto O = s.cranial.head_center;
    const float R = s.cranial.skull_radius;
    std::vector<FittedRibbon *> courses;
    if (inner) {
        for (auto &r : sol.bed)
            courses.push_back(&r);
    } else {
        for (auto &r : sol.ribbons)
            if (!r.hanging && std::string_view(r.role) != "Ahoge" && std::string_view(r.role) != "BraidBead")
                courses.push_back(&r);
    }
    std::stable_sort(courses.begin(), courses.end(), [&](const auto *a, const auto *b) {
        auto quality = [&](const FittedRibbon &r) {
            const auto p = (center(r.rings.front()) - O) * (1 / R);
            return std::min(3.f, r.length / R) + width(r.rings.front()) / R - std::abs(std::hypot(p.x, p.y) - .60f);
        };
        return quality(*a) > quality(*b);
    });
    for (auto *r : courses) {
        const auto p = center(r->rings.front()) - O;
        const auto azimuth = (std::atan2(p.y, p.x) + pi) / (2.f * pi);
        auto &used = sectors[std::min(sectors.size() - 1, size_t(azimuth * sectors.size()))];
        const int allowance = sol.budget - sol.triangles - (inner ? 360 : 0);
        const auto old_cost = r->cost();
        if ((!used && (crown.extend(*r, 1.f, inner, allowance) || crown.extend(*r, .72f, inner, allowance))) ||
            crown.extend(*r, .28f, inner, allowance)) {
            if (r->cost() - old_cost > 24)
                ++used;
            sol.triangles += r->cost() - old_cost;
        }
    }
}

void fill_crown_seams(const SourceAnalysis &s, WlrSolution &sol) {
    if (sol.scalp.faces.empty() || sol.budget - sol.triangles < 102)
        return;
    const CrownArches crown(s, sol.scalp);
    const SupportFit fit(s);
    CoverView ribbons({0, 0, 1}), cap({0, 0, 1});
    auto add = [&](const FittedRibbon &r, CoverView &v) {
        loft_faces(r, [&](Slice f) { v.add(fit.normalized(f)); });
    };
    for (const auto f : sol.scalp.faces)
        cap.add(fit.normalized({sol.scalp.points[f[0]], sol.scalp.points[f[1]], sol.scalp.points[f[2]]}));
    for (const auto &r : sol.ribbons)
        add(r, ribbons);
    for (const auto &r : sol.bed)
        add(r, ribbons);
    std::vector<Vec3f> exposed;
    for (int y = -18; y <= 18; ++y)
        for (int x = -18; x <= 18; ++x) {
            Vec3f p{x * .03f, y * .03f, 1.22f};
            if (p.x * p.x + p.y * p.y > .53f * .53f)
                continue;
            if (auto z = cap.depth_at(p)) {
                p.z = *z + .004f;
                if (!ribbons.covers(p, 0.f, INFINITY))
                    exposed.push_back(p);
            }
        }
    if (exposed.size() < 8)
        return;
    struct Offer { FittedRibbon ribbon; CoverView view{{0, 0, 1}}; };
    std::vector<Offer> offers;
    for (int i = 0; i < 24; ++i) {
        auto r = crown.lap(2.f * pi * i / 24.f);
        if (r.apex) {
            offers.push_back({std::move(r)});
            add(offers.back().ribbon, offers.back().view);
        }
    }
    for (int i = 0; i < 5 && sol.ribbons.size() + sol.bed.size() + 1 < 95; ++i) {
        auto best = offers.end();
        size_t gain = 5;
        for (auto it = offers.begin(); it != offers.end(); ++it) {
            if (it->ribbon.rings.empty() || sol.triangles + it->ribbon.cost() > sol.budget)
                continue;
            const size_t hits = std::ranges::count_if(exposed, [&](Vec3f p) { return it->view.covers(p, 0.f, INFINITY); });
            if (hits > gain) {
                best = it;
                gain = hits;
            }
        }
        if (best == offers.end())
            break;
        std::erase_if(exposed, [&](Vec3f p) { return best->view.covers(p, 0.f, INFINITY); });
        sol.triangles += best->ribbon.cost();
        BedStrip bed;
        static_cast<FittedRibbon &>(bed) = std::move(best->ribbon);
        bed.id = -1 - int(sol.bed.size());
        bed.owner = bed.neighbor = invalid_id;
        sol.bed.push_back(std::move(bed));
    }
}

void widen_forehead(const SourceAnalysis &s, WlrSolution &sol) {
    for (auto &r : sol.ribbons) {
        const bool fringe = std::string_view(r.role).ends_with("Fringe");
        const auto O = s.cranial.head_center;
        const auto R = s.cranial.skull_radius;
        const auto shoulder = (sample(r, .48f) - O) * (1 / R);
        const bool temple = !r.hanging && shoulder.x > .30f && shoulder.z > -.25f &&
                            shoulder.z < .85f && std::abs(shoulder.y) < 1.28f;
        if (!fringe && !temple)
            continue;
        for (float extra : {.49f, .34f, .21f}) {
            auto trial = r;
            for (size_t i = 1; i + 1 < trial.rings.size(); ++i) {
                const float u = float(i) / (trial.rings.size() - 1);
                const float fade = std::min({1.f, u * 5.f, (1.f - u) * 8.f});
                auto &ring = trial.rings[i];
                const auto half = (ring[2] - ring[0]) * (.5f * extra * fade * (fringe ? 1.f : .69f));
                ring[0] = ring[0] - half;
                ring[2] = ring[2] + half;
            }
            if (protect_loft_turns(trial.rings, trial.apex) && supported_aperture(trial, s)) {
                metrics(trial, s, false);
                r = std::move(trial);
                break;
            }
        }
    }
}

void cover_exposed(const StructuralAnalysis &a, WlrSolution &sol) {
    CoverageDemand demand(a.source);
    for (const auto &r : sol.ribbons)
        demand.add(r, true);
    demand.index_layer(true);
    for (auto f : sol.scalp.faces) {
        const auto q = demand.safety.normalized({sol.scalp.points[f[0]], sol.scalp.points[f[1]], sol.scalp.points[f[2]]});
        for (auto &view : demand.views)
            view.add(q);
    }
    demand.update();
    if (!sol.skip_base && sol.budget - sol.triangles >= 54) {
        struct Course {
            FittedRibbon ribbon;
            std::vector<size_t> cells;
        };
        std::vector<Course> courses;
        std::vector<std::vector<size_t>> visible(demand.views.size());
        std::map<std::pair<Bin, int>, size_t> seeds;
        auto bin = [](float x) { return int(std::floor(x / .135f)); };
        auto weight = [](const CoverageDemand::Cell &c) {
            if (c.surface_depth)
                return c.area * 5.5f;
            if (std::isfinite(c.min_depth))
                return c.area * 9.f;
            if (c.p.x < -.45f && c.p.z < -.44f && std::abs(c.p.y) < .60f)
                return c.area * 3.f;
            return c.area * (c.p.z < -.65f ? .90f : .55f);
        };
        auto forehead_seed = [&](const CoverageDemand::Cell &cell) {
            return !sol.scalp.faces.empty() && cell.p.x > .44f && cell.p.z > -.24f && std::abs(cell.p.y) < .90f &&
                   cell.view == int(demand.cranial_view_start) + 1;
        };
        for (size_t i = 0; i < demand.cells.size(); ++i) {
            const auto &cell = demand.cells[i];
            if (cell.covered)
                continue;
            visible[cell.view].push_back(i);
            if (coverage_aperture(cell.p) && !forehead_seed(cell))
                continue;
            const Bin key{bin(cell.p.x), bin(cell.p.y), bin(cell.p.z)};
            auto [it, added] = seeds.try_emplace(std::pair{key, size_t(cell.view) >= demand.cranial_view_start ? cell.view : -1}, i);
            if (!added && weight(cell) > weight(demand.cells[it->second]))
                it->second = i;
        }
        const int budget = std::min(sol.budget - sol.triangles, sol.budget * 34 / 100);
        const int stop = std::min(sol.triangles + budget, sol.budget - (sol.scalp.faces.empty() ? 0 : 760));
        auto candidates = [&] {
            courses.clear();
            for (const auto &[key, id] : seeds) {
                const auto &seed = demand.cells[id];
                if (seed.covered)
                    continue;
                const bool forehead = forehead_seed(seed);
                constexpr std::array modes{CoverageTrace::geodesic, CoverageTrace::flow, CoverageTrace::meridian};
                for (size_t mode = 0; mode <= modes.size() + size_t(forehead); ++mode) {
                    const bool from_view = mode >= modes.size();
                    const bool underlap = mode > modes.size();
                    if (from_view && size_t(seed.view) < demand.cranial_view_start && seed.p.x > -.45f)
                        continue;
                    auto route = from_view ? trace_visible_course(a, seed.ref, demand.views[seed.view].eye, underlap)
                                           : trace_coverage(a, seed.ref, modes[mode]);
                    if (route.stations.size() < 5) {
                        ++sol.bed_route_rejections;
                        continue;
                    }
                    // Prefer the distal end of the traced sheet. If it crosses a sharp
                    // fold that a diamond cannot follow, end on a supported station above it.
                    for (float trim : {1.f, .80f, .66f}) {
                        if (trim < 1.f)
                            route.stations.resize(std::max(size_t{5}, size_t(route.stations.size() * trim)));
                        FittedRibbon r;
                        for (auto [width, depth, bank] : {std::tuple{.48f, .022f, .013f}, {.42f, .014f, -.012f}, {.35f, .007f, .008f}, {.29f, .005f, -.006f}}) {
                            r = fit_bed(a, route, demand, underlap ? .82f * width : width, depth, bank, underlap);
                            if (r.apex && r.cost() <= sol.budget - sol.triangles && r.cost() <= budget &&
                                demand.clear(r, sol, underlap))
                                break;
                            r = {};
                        }
                        if (!r.apex)
                            continue;
                        Course c{std::move(r), {}};
                        std::vector<Slice> faces;
                        loft_faces(c.ribbon, [&](Slice f) { faces.push_back(demand.safety.normalized(f)); });
                        float gain = 0;
                        for (size_t j = 0; j < visible.size(); ++j) {
                            CoverView view(demand.views[j].eye);
                            for (const auto &f : faces)
                                view.add(f);
                            for (auto k : visible[j]) {
                                const auto &cell = demand.cells[k];
                                if (!cell.covered && demand.covers(cell, view)) {
                                    c.cells.push_back(k);
                                    gain += weight(cell);
                                }
                            }
                        }
                        if (gain >= .095f) {
                            courses.push_back(std::move(c));
                            break;
                        }
                    }
                }
            }
        };
        auto allocate = [&] {
            unsigned fringe_underlaps = 0;
            while (sol.bed.size() + fringe_underlaps < bed_limit) {
                auto best = courses.end();
                float best_score = 0;
                for (auto it = courses.begin(); it != courses.end(); ++it) {
                    const bool underlap = std::string_view(it->ribbon.role) == "FringeUnderlap";
                    if (it->cells.empty() || sol.triangles + it->ribbon.cost() > stop || (underlap && fringe_underlaps == 4))
                        continue;
                    float gain = 0;
                    for (auto id : it->cells)
                        if (!demand.cells[id].covered)
                            gain += weight(demand.cells[id]);
                    const float score = gain / std::sqrt(float(it->ribbon.cost()));
                    if (gain > .065f && score > best_score) {
                        best = it;
                        best_score = score;
                    }
                }
                if (best == courses.end())
                    break;
                auto &r = best->ribbon;
                const bool underlap = std::string_view(r.role) == "FringeUnderlap";
                if (demand.clear(r, sol, underlap)) {
                    sol.triangles += r.cost();
                    demand.add(r);
                    demand.index_layer(false);
                    for (auto id : best->cells)
                        demand.cells[id].covered = true;
                    if (underlap) {
                        r.id = -1000 - int(fringe_underlaps++);
                        sol.ribbons.push_back(std::move(r));
                    } else {
                        BedStrip bed;
                        static_cast<FittedRibbon &>(bed) = std::move(r);
                        bed.id = -1 - int(sol.bed.size());
                        bed.owner = bed.neighbor = invalid_id;
                        sol.bed.push_back(std::move(bed));
                    }
                }
                best->cells.clear();
            }
        };
        candidates();
        allocate();
    }
    if (sol.only_base) {
        for (auto &view : demand.views) {
            view.faces.clear();
            view.bins.clear();
        }
        for (const auto &r : sol.bed)
            loft_faces(r, [&](Slice f) { for (auto &view : demand.views) view.add(demand.safety.normalized(f)); });
        for (auto f : sol.scalp.faces) {
            const auto q = demand.safety.normalized({sol.scalp.points[f[0]], sol.scalp.points[f[1]], sol.scalp.points[f[2]]});
            for (auto &view : demand.views)
                view.add(q);
        }
        for (auto &c : demand.cells)
            c.covered = demand.covers(c, demand.views[c.view]);
    }
    for (auto &c : demand.cells) {
        if (std::isfinite(c.min_depth))
            continue;
        ++sol.envelope_cells;
        sol.envelope_area += c.area;
        if (!c.covered) {
            ++sol.bald_cells;
            sol.uncovered_area += c.area;
        }
    }
}

struct Choice {
    std::vector<FittedRibbon> levels;
    std::vector<int> cells;
    float importance{}, quality{};
    int selected = -1;
    bool mandatory{};
};
struct Offer {
    double gain;
    int id, revision;
    bool operator<(const Offer &b) const { return gain == b.gain ? id > b.id : gain < b.gain; }
};
// Long limbs use a second chart. Its nodes are measured transverse windows,
// not isolated peaks. Each transition consumes exactly one supported slice.
struct HangingChart {
    const HangingField &h;
    const StructuralAnalysis &analysis;
    const SourceAnalysis &s;
    const float R;
    struct Window {
        Vec3f p;
        int face;
        std::vector<int> links;
        float value{}, score{}, width{};
        Vec3f velocity{};
        int parent{-1}, start{};
    };
    std::vector<std::vector<Window>> nodes;
    std::vector<std::vector<float>> demand;
    HangingChart(const HangingField &field, const StructuralAnalysis &source)
        : h(field), analysis(source), s(source.source), R(s.cranial.skull_radius), nodes(h.sections.size()), demand(nodes.size()) {
        for (int k = 0; k < int(nodes.size()); ++k) {
            auto &samples = h.sections[k];
            demand[k].assign(samples.size(), 1.f);
            std::set<std::pair<int, int>> seen;
            for (auto &sample : samples) {
                auto p = sample.p;
                if (!seen.emplace(int(std::floor(p.x / .105f)), int(std::floor(p.y / .105f))).second)
                    continue;
                Vec3f sum{};
                float mass = 0;
                for (auto &q : samples) {
                    auto d = p - q.p;
                    float w = q.area * std::max(0.f, 1 - dot(d, d) / .09f);
                    sum = sum + q.p * w;
                    mass += w;
                }
                if (mass <= 0)
                    continue;
                p = lerp(p, sum * (1 / mass), .83f);
                p.z = -h.top - h.step * k;
                Window v{};
                v.p = p;
                v.face = sample.face;
                if (k)
                    for (int j = 0; j < int(nodes[k - 1].size()); ++j) {
                        auto a = nodes[k - 1][j].p;
                        if (h.paired && a.y * p.y < 0)
                            continue;
                        if (length(p - a) < .39f)
                            v.links.push_back(j);
                    }
                nodes[k].push_back(std::move(v));
            }
        }
    }
    struct Path {
        std::vector<Window> rows;
        float score{};
        Vec3f axis;
    };
    Path trace(Vec3f axis, int sign, bool distal) {
        Vec3f normal{axis.y, -axis.x, 0};
        float best = 0;
        int end = -1, index = -1;
        for (int k = 0; k < int(nodes.size()); ++k) {
            auto &samples = h.sections[k];
            for (int i = 0; i < int(nodes[k].size()); ++i) {
                auto &w = nodes[k][i];
                w.score = -1e6f;
                if (sign * w.p.y < 0)
                    continue;
                float weight = 0, mass = 0, second = 0;
                for (int j = 0; j < int(samples.size()); ++j) {
                    auto &q = samples[j];
                    auto d = q.p - w.p;
                    float u = dot(d, axis), v = dot(d, normal);
                    float rho = u * u / .20f + v * v / .084f;
                    if (rho > 1)
                        continue;
                    float a = q.area * (1 - .65f * rho);
                    weight += a * demand[k][j];
                    mass += a;
                    second += a * u * u;
                }
                w.width = h.braided ? std::clamp(2.65f * std::sqrt(second / std::max(1e-8f, mass)), .15f, .37f)
                                    : std::clamp(3.9f * std::sqrt(second / std::max(1e-8f, mass)), .22f, .68f);
                w.value = std::sqrt(weight) * (.35f + .65f * std::min(1.f, k * .25f)) * (1.f + .55f * k / nodes.size());
                w.parent = -1;
                w.start = k;
                w.velocity = {};
                float prior = k <= 2 ? 0.f : -1e6f;
                for (int j : w.links) {
                    auto &a = nodes[k - 1][j];
                    auto v = w.p - a.p;
                    auto dv = v - a.velocity;
                    float cost = .30f * (v.x * v.x + v.y * v.y) + 1.45f * (dv.x * dv.x + dv.y * dv.y);
                    if (a.score - cost > prior) {
                        prior = a.score - cost;
                        w.parent = j;
                        w.start = a.start;
                        w.velocity = v;
                    }
                }
                w.score = prior + w.value;
                if (k - w.start < 8 || (distal && k + 4 < int(nodes.size())))
                    continue;
                float score = w.score / std::pow(float(k - w.start + 1), .47f);
                if (score > best) {
                    best = score;
                    end = k;
                    index = i;
                }
            }
        }
        Path path{{}, best, axis};
        for (int k = end; index >= 0; --k) {
            auto &w = nodes[k][index];
            path.rows.push_back(w);
            index = w.parent;
        }
        std::ranges::reverse(path.rows);
        return path;
    }
    FittedRibbon fit(const Path &path, int id, int rings) {
        FittedRibbon r;
        r.id = id;
        r.hanging = true;
        r.confidence = 1;
        auto axis = path.axis;
        Vec3f n{axis.y, -axis.x, 0};
        auto &v = path.rows;
        int last = int(v.size()) - 1;
        if (h.paired) {
            r.bundle = 1000000 + int(v.back().p.y > 0);
            r.role = h.braided ? "BraidBead" : "Twintail";
            if (h.braided)
                r.braid_band = 0;
        } else
            r.role = "Posterior";
        // Fix the outward flank for the full path, including inside turns.
        if (dot(n, s.faces[v[last / 2].face].normal) < 0)
            n = n * (-1.f);
        std::vector<Vec3f> points;
        std::vector<float> widths;
        for (auto &a : v) {
            points.push_back(a.p);
            widths.push_back(a.width);
        }
        for (int pass = 0; pass < 5; ++pass) {
            auto x = points;
            auto w = widths;
            for (int j = 1; j < last; ++j) {
                points[j] = x[j] * .5f + (x[j - 1] + x[j + 1]) * .25f;
                widths[j] = w[j] * .5f + .25f * (w[j - 1] + w[j + 1]);
            }
        }
        for (int j = 0; j < rings; ++j) {
            float u = float(j) / rings;
            float f = last * u;
            int k = int(f);
            auto c = s.cranial.head_center + lerp(points[k], points[k + 1], f - k) * R;
            float fade = std::clamp((1 - u) * last / 4.f, 0.f, 1.f);
            float w = R * std::lerp(widths[k], widths[k + 1], f - k) * (.5f * fade * (2 - fade));
            auto tangent = unit(points[std::min(last, k + 1)] - points[std::max(0, k - 1)]);
            auto flank = unit(n - tangent * dot(n, tangent));
            if (h.paired) {
                auto source_n = s.faces[v[k].face].normal;
                source_n = unit(source_n - tangent * dot(source_n, tangent));
                if (dot(source_n, flank) > .2f)
                    flank = unit(lerp(flank, source_n, h.braided ? .54f : .28f));
            }
            auto lateral = unit(cross(tangent, flank));
            if (dot(lateral, axis) < 0)
                lateral = lateral * -1.f;
            r.rings.push_back({c - lateral * w, c + flank * ((h.braided ? .88f : .55f) * w),
                               c + lateral * w, c - flank * ((h.braided ? .71f : .46f) * w)});
            r.support.push_back(v[int(f + .5f)].face);
        }
        r.apex = s.cranial.head_center + points.back() * R;
        return r;
    }
    // Correct high curvature locally. Uniform heat flow on a long path
    // erases successive opposing bends while a single tip is converging.
    bool fair(FittedRibbon &r) const {
        auto candidate = r;
        for (int pass = 0; pass < 32; ++pass) {
            auto test = candidate;
            if (protect_loft_turns(test.rings, test.apex)) {
                metrics(test, s, false);
                if (test.turn < 27.8f && test.spike < .149f) {
                    r = std::move(test);
                    return true;
                }
            }
            auto prev = candidate.rings;
            for (size_t j = 1; j < prev.size(); ++j) {
                float turn = 0;
                Ring mean;
                for (int k = 0; k < 4; ++k) {
                    auto next = j + 1 < prev.size() ? prev[j + 1][k] : *candidate.apex;
                    mean[k] = (next + prev[j - 1][k]) * .5f;
                    turn = std::max(turn, angle(prev[j][k] - prev[j - 1][k], next - prev[j][k]));
                }
                float step = std::clamp((turn - 21.f) / std::max(turn, 1.f), .028f, .48f);
                for (int k = 0; k < 4; ++k)
                    candidate.rings[j][k] = lerp(prev[j][k], mean[k], step);
            }
        }
        return condition(r, s, 20);
    }
    // Suppress both the sampled route and the actual fitted footprint.
    // At a tight turn fairing can move a rail out of its source window.
    float consume(const FittedRibbon &r, const Path &path, bool commit) {
        float gain = 0;
        for (int k = 0; k < int(nodes.size()); ++k) {
            auto &samples = h.sections[k];
            int j0 = k - path.rows.back().start;
            for (int j = 0; j < int(samples.size()); ++j) {
                auto p = s.cranial.head_center + samples[j].p * R;
                float best = .34f;
                for (size_t i = 0; i < r.rings.size(); ++i) {
                    auto &a = r.rings[i];
                    bool tip = i + 1 == r.rings.size();
                    auto &b = r.rings[tip ? i : i + 1];
                    auto start = center(a), end = tip ? *r.apex : center(b);
                    if (p.z > start.z + .25f * R || p.z < end.z - .25f * R)
                        continue;
                    auto v = end - start;
                    float t = std::clamp(dot(p - start, v) / dot(v, v), 0.f, 1.f);
                    auto x = lerp(a[0], tip ? end : b[0], t), y = lerp(a[2], tip ? end : b[2], t);
                    auto d = y - x;
                    float u = std::clamp(dot(p - x, d) / std::max(1e-10f, dot(d, d)), 0.f, 1.f);
                    float thickness = .23f * length(d) * (1 - std::abs(2 * u - 1));
                    best = std::min(best, (length(p - lerp(x, y, u)) - thickness) / R);
                }
                auto &w = demand[k][j];
                float residual = std::clamp((best - .055f) * 6.7f, .001f, 1.f);
                gain += samples[j].area * std::max(0.f, w - residual);
                if (commit) {
                    w = std::min(w, residual);
                    if (j0 >= 0 && j0 < int(path.rows.size()) && length(path.rows[j0].p - samples[j].p) < .29f)
                        w *= .28f;
                }
            }
        }
        return gain;
    }
    std::vector<FittedRibbon> allocate(WlrSolution &sol, int first) {
        std::vector<FittedRibbon> result;
        bool rich = sol.budget >= 12000;
        int limit = int((sol.budget - sol.triangles) * (h.braided ? .34f : rich ? .53f : h.paired ? .68f : .55f));
        int quiet = 0;
        for (int i = 0; i < 24 && result.size() < (h.paired ? 12u : 8u) && limit >= 62; ++i) {
            int sign = h.paired ? (i % 2 ? 1 : -1) : 0;
            Path best;
            FittedRibbon winner;
            float value = 0;
            for (int k = 0; k < 4; ++k) {
                float a = k * pi * .25f;
                Vec3f axis{std::sin(a), std::cos(a), 0};
                auto p = trace(axis, sign, i < 2);
                if (p.rows.empty())
                    p = trace(axis, sign, false);
                if (p.rows.empty())
                    continue;
                int n = std::max(rich ? 14 : 7, int(p.rows.size() * (rich ? .73f : .37f)));
                n = std::min(n, (limit + 2) / 8);
                auto r = fit(p, first + i, n);
                if (!fair(r))
                    continue;
                auto gain = consume(r, p, false) / std::sqrt(float(r.cost()));
                if (gain > value) {
                    value = gain;
                    best = std::move(p);
                    winner = std::move(r);
                }
            }
            if (value < .007f) {
                if (++quiet >= 2)
                    break;
                continue;
            }
            quiet = 0;
            const auto distal = winner;
            if (!extend_to_root(winner, analysis)) {
                ++sol.hanging_root_rejections;
                consume(distal, best, true);
                continue;
            }
            // The attachment sweep is densely sampled for certification.
            // Buy the least expensive fitted LOD that preserves the shape.
            for (float stride : {.18f, .14f}) {
                const int rings = std::max(8, int(std::ceil(winner.length / (stride * R))));
                if (size_t(rings) >= winner.rings.size())
                    continue;
                auto lod = level(winner, rings);
                if (!condition(lod, s, 4))
                    continue;
                float deviation = 0;
                for (int j = 0; j < int(winner.rings.size()); ++j) {
                    const float u = float(j) / winner.rings.size();
                    deviation = std::max(deviation, length(sample(lod, u) - winner.rings[j][1]));
                }
                if (deviation <= .035f * R) {
                    winner = std::move(lod);
                    break;
                }
            }
            if (winner.cost() > limit) {
                ++sol.hanging_budget_rejections;
                consume(distal, best, true);
                continue;
            }
            if (!supported_aperture(winner, s)) {
                ++sol.exclusion_rejections;
                consume(distal, best, true);
                continue;
            }
            ++sol.hanging_root_extensions;
            winner.terminal_state = Endpoint::CoverageTip;
            metrics(winner, s);
            consume(distal, best, true);
            limit -= winner.cost();
            sol.triangles += winner.cost();
            result.push_back(std::move(winner));
        }
        return result;
    }
};
// Contacts refer to immutable, already admitted triangles. In particular a
// guide pin (which can be arbitrarily far from the mesh) is not a contact.
struct Contact {
    Vec3f point{};
    float distance{INFINITY};
    int parent{};
    Endpoint kind{};
};
void project(Contact &best, Vec3f p, const FittedRibbon &r, Endpoint kind, float ceiling = INFINITY) {
    auto test = [&](Vec3f q) {
        float d = length(q - p);
        if (q.z < ceiling && d < best.distance)
            best = {q, d, r.id, kind};
    };
    auto triangle = [&](Vec3f a, Vec3f b, Vec3f c) {
        auto u = b - a, v = c - a, n = cross(u, v);
        float n2 = dot(n, n);
        if (n2 < 1e-30f)
            return;
        float x = dot(cross(p - a, v), n) / n2, y = dot(cross(u, p - a), n) / n2;
        if (x >= 0 && y >= 0 && x + y <= 1) {
            test(a + u * x + v * y);
            return;
        }
        auto edge = [&](Vec3f l, Vec3f h) {
            auto d = h - l;
            test(l + d * std::clamp(dot(p - l, d) / std::max(1e-25f, dot(d, d)), 0.f, 1.f));
        };
        if (x < 0)
            edge(a, c);
        if (y < 0)
            edge(a, b);
        if (x + y > 1)
            edge(b, c);
    };
    for (size_t j = 1; j < r.rings.size(); ++j) {
        auto &a = r.rings[j - 1], &b = r.rings[j];
        if (length(p - a[1]) > best.distance + width(a) + width(b) + length(b[1] - a[1]))
            continue;
        for (int k = 0; k < 4; ++k) {
            int l = (k + 1) % 4;
            triangle(a[k], a[l], b[l]);
            triangle(a[k], b[l], b[k]);
        }
    }
}
bool broad(const FittedRibbon &r) {
    float peak = 0;
    for (auto &section : r.rings)
        peak = std::max(peak, width(section));
    return width(r.rings.front()) > .75f * peak;
}
// Constrained proximal refit. The root cap's actual triangulation uses the
// L-R diagonal for tapered lofts and F-D for cuts. Seat that diagonal, not
// the guide, and let the displacement die away at the end of the shoulder.
Vec3f cap_anchor(const FittedRibbon &r) {
    auto &a = r.rings.front();
    return r.apex ? center(a) : (a[1] + a[3]) * .5f;
}
bool admit(FittedRibbon &r, const Contact &contact, const SourceAnalysis &s) {
    float R = s.cranial.skull_radius;
    auto shift = contact.point - cap_anchor(r);
    float w = width(r.rings.front());
    const auto p = (cap_anchor(r) - s.cranial.head_center) * (1 / R);
    const bool cranial = p.z > -.12f && p.x > .36f && std::abs(p.y) < 1.22f;
    for (float extent : {.32f, .52f, .72f}) {
        auto t = r;
        float reach = std::min(extent * r.length, std::max(2.2f * w, 4.f * contact.distance) + .10f * R);
        float arc = 0;
        for (size_t j = 0; j + 1 < t.rings.size(); ++j) {
            auto &a = t.rings[j];
            if (j)
                arc += length(center(a) - center(r.rings[j - 1]));
            if (arc >= reach)
                break;
            float u = arc / reach;
            float weight = 1 - u * u * (3 - 2 * u);
            auto mid = j ? center(a) : cap_anchor(r);
            // Keep the visible forehead section. Only the proximal lap may contract.
            const float taper = cranial ? .16f : .68f;
            for (auto &q : a)
                q = mid + (q - mid) * (1 - taper * weight) + shift * weight;
        }
        if (!condition(t, s, 8) || (!cranial && broad(t)))
            continue;
        t.contact_gap = length(cap_anchor(t) - contact.point) / R;
        if (t.contact_gap > 1e-5f)
            continue;
        metrics(t, s);
        t.root_state = contact.kind;
        t.parent = contact.parent;
        t.root_shift = contact.distance / R;
        r = std::move(t);
        return true;
    }
    return false;
}
// Raised locks can have their first trace above the main shell. Refit the
// departure as part of the loft, keeping the observed distal arc and apex.
// A free-space chord to a distant scalp projection is not a valid stalk.
bool departure(FittedRibbon &r, const Contact &owner, const SourceAnalysis &s) {
    float R = s.cranial.skull_radius;
    if (!r.apex || owner.distance > .65f * R || owner.kind == Endpoint::ScalpRoot)
        return false;
    auto p = owner.point, q = center(r.rings.front());
    if (p.z >= q.z || crosses_cavity(s, p, q))
        return false;
    const int n = int(r.rings.size());
    auto fwd = unit(center(r.rings[1]) - q);
    for (float bend : {.37f, .18f, .52f}) {
        std::vector<Vec3f> knots{p};
        std::vector<float> arc{0};
        auto append = [&](Vec3f x) {
            arc.push_back(arc.back() + length(x - knots.back()));
            knots.push_back(x);
        };
        auto handle = q - fwd * (owner.distance * bend);
        for (int j = 1; j < 12; ++j) {
            float u = j / 12.f;
            auto x = lerp(lerp(p, handle, u), lerp(handle, q, u), u);
            if (!has_exterior_within(s, x, .13f * R))
                break;
            append(x);
        }
        if (knots.size() < 12)
            continue;
        for (auto &ring : r.rings)
            append(center(ring));
        append(*r.apex);
        FittedRibbon t = r;
        auto sample_arc = [&](float d) {
            int k = std::clamp(int(std::lower_bound(arc.begin(), arc.end(), d) - arc.begin()), 1, int(arc.size() - 1));
            return lerp(knots[k - 1], knots[k], (d - arc[k - 1]) / std::max(1e-10f, arc[k] - arc[k - 1]));
        };
        Vec3f prev{}, side{};
        for (int j = 0; j < n; ++j) {
            float u = float(j) / n, d = arc.back() * u;
            auto c = sample_arc(d);
            auto tangent = unit(sample_arc(std::min(arc.back(), d + arc.back() / n)) -
                                sample_arc(std::max(0.f, d - arc.back() / n)));
            if (j)
                side = unit(transport_section(side, prev, tangent));
            else {
                auto v = r.rings[0][2] - r.rings[0][0];
                side = unit(v - tangent * dot(v, tangent));
            }
            prev = tangent;
            float w = .5f * width(r.rings[j]) * std::lerp(.30f, 1.f, std::min(1.f, u * 3));
            auto rise = cross(tangent, side) * (.22f * w);
            t.rings[j] = {c - side * w, c + rise, c + side * w, c - rise * .65f};
        }
        if (!condition(t, s, 16) || broad(t))
            continue;
        metrics(t, s);
        if (t.surface_error > .145f || length(cap_anchor(t) - p) > 1e-5f * R)
            continue;
        t.contact_gap = length(cap_anchor(t) - p) / R;
        t.parent = owner.parent;
        t.root_state = owner.kind;
        t.root_shift = owner.distance / R;
        r = std::move(t);
        return true;
    }
    return false;
}
bool underlap(FittedRibbon &r, const Contact &end, const SourceAnalysis &s) {
    float R = s.cranial.skull_radius;
    if (end.distance > std::min(.12f * R, .15f * r.length) || crosses_cavity(s, *r.apex, end.point))
        return false;
    auto t = r;
    auto shift = end.point - *t.apex;
    t.apex = end.point;
    for (size_t j = 1; j < t.rings.size(); ++j) {
        float u = std::clamp((float(j) / t.rings.size() - .60f) / .40f, 0.f, 1.f);
        for (auto &p : t.rings[j])
            p = p + shift * (u * u * (3 - 2 * u));
    }
    if (!condition(t, s, 12) || length(cap_anchor(t) - cap_anchor(r)) > 1e-5f * R)
        return false;
    metrics(t, s);
    t.terminal_gap = length(*t.apex - end.point) / R;
    t.terminal_support = end.parent;
    t.terminal_state = Endpoint::ParentContinuation;
    r = std::move(t);
    return true;
}
void ownership(WlrSolution &sol, const SourceAnalysis &s, size_t admitted = 0, size_t limit = SIZE_MAX) {
    const float R = s.cranial.skull_radius;
    auto &cards = sol.ribbons;
    std::vector<Contact> contacts(cards.size());
    std::vector<Contact> returns(cards.size());
    std::vector<bool> accepted(cards.size());
    std::vector<bool> root_refit_failed(cards.size()), root_order_failed(cards.size()), terminal_refit_failed(cards.size());
    std::map<int, size_t> index;
    for (size_t i = 0; i < cards.size(); ++i)
        index.emplace(cards[i].id, i);
    auto preserves_order = [&](const FittedRibbon &trial) {
        for (auto &q : sol.crossings) {
            if (trial.id != q.first && trial.id != q.second)
                continue;
            bool first = trial.id == q.first;
            auto it = index.find(first ? q.second : q.first);
            if (it == index.end() || !accepted[it->second])
                continue;
            auto &other = cards[it->second];
            auto gap = sample(first ? trial : other, q.u) - sample(first ? other : trial, q.v);
            if (q.sign * dot(gap, q.axis) <= 0)
                return false;
        }
        return true;
    };
    auto needs_end = [](const FittedRibbon &r) {
        return r.terminal_state == Endpoint::Unresolved && std::string_view(r.role) != "Ahoge";
    };
    // Only admitted visual locks may own an underlap or a raised departure.
    size_t count = admitted;
    for (size_t i = 0; i < cards.size(); ++i) {
        auto &r = cards[i];
        const bool traced_hanging = r.hanging && r.root_state != Endpoint::Unresolved;
        if (i < admitted || traced_hanging) {
            accepted[i] = true;
            continue;
        }
        auto p = cap_anchor(r);
        auto &best = contacts[i];
        for (size_t j = 0; j < admitted; ++j)
            if (!cards[j].hanging) {
                project(best, p, cards[j], Endpoint::ParentContinuation);
                if (needs_end(r) && r.apex)
                    project(returns[i], *r.apex, cards[j], Endpoint::ParentContinuation);
            }
        if (auto pin = pin_to_scalp(s.scalp, p)) {
            auto q = scalp_pin_position(s.scalp, *pin);
            float d = length(p - q);
            if (d < best.distance && d < .085f * R)
                best = {q, d, invalid_id, Endpoint::ScalpRoot};
        }
    }
    for (float radius : {.04f, .085f, .15f, .24f}) {
        bool progress = true;
        while (progress) {
            progress = false;
            for (size_t i = 0; i < cards.size(); ++i) {
                auto &r = cards[i];
                if (accepted[i] || count >= limit || (admitted && sol.triangles + r.cost() > sol.budget))
                    continue;
                auto &best = contacts[i];
                const bool convergence = std::string_view(r.role) != "Ahoge" &&
                                         (r.root_state == Endpoint::CrownRoot || r.root_state == Endpoint::PartRoot);
                if (!convergence && best.distance > std::min(radius * R, .26f * r.length))
                    continue;
                if (needs_end(r) && returns[i].distance > .12f * R)
                    continue;
                auto p = cap_anchor(r);
                auto trial = r;
                if (!convergence && (crosses_cavity(s, p, best.point) || !admit(trial, best, s))) {
                    root_refit_failed[i] = true;
                    best = {};
                    continue;
                }
                if (needs_end(r) && !underlap(trial, returns[i], s)) {
                    terminal_refit_failed[i] = true;
                    returns[i] = {};
                    continue;
                }
                if (!convergence && !preserves_order(trial)) {
                    root_order_failed[i] = true;
                    best = {};
                    continue;
                }
                if (!supported_aperture(trial, s)) {
                    ++sol.exclusion_rejections;
                    continue;
                }
                r = std::move(trial);
                ++count;
                if (admitted)
                    sol.triangles += r.cost();
                accepted[i] = true;
                progress = true;
                for (size_t j = 0; j < cards.size(); ++j)
                    if (!accepted[j]) {
                        project(contacts[j], cap_anchor(cards[j]), r, Endpoint::ParentContinuation);
                        if (needs_end(cards[j]) && cards[j].apex)
                            project(returns[j], *cards[j].apex, r, Endpoint::ParentContinuation);
                    }
            }
        }
    }
    for (size_t i = 0; i < cards.size(); ++i) {
        auto &r = cards[i];
        if (accepted[i] || std::string_view(r.role) != "Ahoge" || count >= limit ||
            (admitted && sol.triangles + r.cost() > sol.budget))
            continue;
        std::vector<Contact> candidates;
        for (size_t j = 0; j < cards.size(); ++j)
            if (accepted[j] && !cards[j].hanging) {
                Contact contact;
                auto p = cap_anchor(r);
                project(contact, p, cards[j], Endpoint::ParentContinuation, center(r.rings.front()).z);
                if (contact.distance < .65f * R)
                    candidates.push_back(contact);
            }
        std::ranges::stable_sort(candidates, {}, &Contact::distance);
        for (auto &contact : candidates) {
            auto trial = r;
            if (departure(trial, contact, s) && supported_aperture(trial, s)) {
                r = std::move(trial);
                accepted[i] = true;
                break;
            }
        }
        if (accepted[i]) {
            ++count;
            if (admitted)
                sol.triangles += r.cost();
        }
    }
    const bool full = count >= limit;
    count = 0;
    for (size_t i = 0; i < cards.size(); ++i) {
        if (!accepted[i]) {
            if (admitted && (full || sol.triangles + cards[i].cost() > sol.budget))
                continue;
            if (needs_end(cards[i]) && returns[i].distance > .12f * R) {
                ++sol.rejected_terminals;
                sol.terminal_refit_failures += terminal_refit_failed[i];
            } else {
                ++sol.rejected_roots;
                sol.root_refit_failures += root_refit_failed[i];
                sol.root_order_failures += root_order_failed[i];
                sol.root_no_contact += !root_refit_failed[i] && !root_order_failed[i];
            }
            if (!admitted)
                sol.triangles -= cards[i].cost();
            continue;
        }
        if (i != count)
            cards[count] = std::move(cards[i]);
        ++count;
    }
    cards.resize(count);
}
void select(const StructuralAnalysis &a, const WlrEvidenceGraph &g, WlrSolution &sol) {
    auto &s = a.source;
    float R = s.cranial.skull_radius;
    const auto O = s.cranial.head_center;
    // Area-weighted demand is independent of ridge density or face count.
    auto bin = [&](Vec3f p) {
        auto v = (p - O) * (1 / (.18f * R));
        return Bin{int(std::floor(v.x)), int(std::floor(v.y)), int(std::floor(v.z))};
    };
    std::map<Bin, int> lookup;
    std::vector<double> weight;
    for (int i = 0; i < int(g.faces.size()); ++i)
        if (s.faces[i].classification == FaceClass::exterior) {
            auto p = g.faces[i].center;
            auto [it, fresh] = lookup.emplace(bin(p), int(weight.size()));
            if (fresh)
                weight.push_back(0);
            weight[it->second] += .5 * s.faces[i].twice_area / (R * R) * (p.x < O.x - .55f * R ? 1.85 : 1.);
        }
    std::vector<FittedRibbon> hanging;
    if (!g.hanging.sections.empty()) {
        HangingChart chart(g.hanging, a);
        hanging = chart.allocate(sol, int(g.hypotheses.size()));
    }
    std::vector<int> occupied(weight.size());
    int fringe_count = 0, bead_count = 0;
    constexpr int fringe_limit = 9;
    std::vector<Choice> choices;
    for (auto &r : sol.ribbons) {
        Choice c;
        std::string_view role = r.role;
        float L = r.length / R;
        c.mandatory = r.terminal == End::blunt;
        if (!hanging.empty() && !c.mandatory && sample(r, .5f).z < O.z - 1.55f * R) {
            if (!g.hanging.braided && (L < 1.1f || center(r.rings.front()).z < O.z - 2.f * R))
                continue;
            if (g.hanging.braided && L < .48f)
                continue;
        }
        const bool pod = role == "Ahoge" || role == "BraidBead";
        if (!c.mandatory && L < (role == "Fringe" ? .58f : .82f) && !pod)
            continue;
        std::set<int> footprint;
        for (auto &ring : r.rings)
            for (int j = 0; j <= 4; ++j) {
                auto p = lerp(ring[0], ring[2], float(j) / 4);
                if (auto it = lookup.find(bin(p)); it != lookup.end())
                    footprint.insert(it->second);
            }
        c.cells.assign(footprint.begin(), footprint.end());
        c.importance = role == "Ahoge"       ? 2.4f
                       : role == "BraidBead" ? 1.8f
                       : role == "Fringe"    ? 1.48f
                       : role == "Twintail"  ? 1.26f
                                             : 1.f;
        const int first = c.mandatory ? 14 : role == "Ahoge" ? 12 : L > 2.6f ? 10 : 8;
        for (int n = first; n <= 24; n += 2) {
            auto l = level(r, n);
            if (!condition(l, s, c.mandatory ? 20 : 8) || (!pod && l.length < .48f * R))
                continue;
            if (c.levels.empty()) {
                metrics(l, s);
                if (!c.mandatory && l.surface_error > .14f)
                    continue;
            }
            c.levels.push_back(std::move(l));
        }
        if (c.levels.empty())
            continue;
        if (r.root_state == Endpoint::CrownRoot || r.root_state == Endpoint::PartRoot)
            c.importance *= 1.45f;
        const float course_width = width(r.rings[r.rings.size() / 2]) / R;
        c.quality = (.68f + .32f * r.confidence) * c.importance *
                    (pod ? 1.f : std::sqrt(std::clamp(course_width / .22f, .25f, 1.8f)) *
                                   std::sqrt(std::clamp(L / 1.2f, .55f, 2.3f))) /
                    (1 + 6 * c.levels[0].surface_error + .004f * c.levels[0].turn);
        if (r.terminal_state != Endpoint::Unresolved)
            c.quality *= 2.f;
        // Favor established hems. Incomplete arcs near the cap are useful
        // only as underlaps, not as a visible second hairline.
        if (!c.mandatory && !pod && r.apex && r.apex->z > O.z + .35f * R &&
            r.terminal_state != Endpoint::ObservedApex)
            c.quality *= .24f;
        if (r.continuations)
            c.quality *= 1.25f;
        if (role == "Posterior" && L > .75f)
            c.quality *= 1.25f;
        choices.push_back(std::move(c));
    }
    sol.lod_candidates = unsigned(choices.size());
    auto fringe = [](const Choice &c) { return std::string_view(c.levels[0].role).ends_with("Fringe"); };
    auto bead = [](const Choice &c) { return std::string_view(c.levels[0].role) == "BraidBead"; };
    auto apply = [&](Choice &c, int sign) {
        fringe_count += sign * int(fringe(c));
        bead_count += sign * int(bead(c));
        c.selected = sign > 0 ? 0 : -1;
        sol.triangles += sign * c.levels.front().cost();
        for (int k : c.cells)
            occupied[k] += sign;
    };
    auto gain = [&](const Choice &c) {
        if (c.selected < 0 && ((fringe(c) && fringe_count >= fringe_limit) || (bead(c) && bead_count >= 10)))
            return 0.0;
        // Courses crossing at a whorl are distinct. Courses running down the
        // same shoulder and to the same tip compete for one visible track.
        const auto &r = c.levels.front();
        if (r.rings.empty())
            return 0.0;
        const auto tip = r.apex.value_or(center(r.rings.back()));
        for (const auto &other : choices) {
            if (&other == &c || other.selected < 0 || other.levels[0].rings.empty() || fringe(c) != fringe(other))
                continue;
            const auto &q = other.levels.front();
            const auto end = q.apex.value_or(center(q.rings.back()));
            const float separation = (fringe(c) ? .12f : .17f) * R;
            if (length(tip - end) < separation && length(sample(r, .5f) - sample(q, .5f)) < separation &&
                length(sample(r, .76f) - sample(q, .76f)) < separation)
                return 0.0;
        }
        double value = 0;
        for (int k : c.cells)
            value += weight[k] / (1 + occupied[k] * occupied[k] * 2.5);
        return value * c.quality;
    };
    auto density = [&](int i) {
        auto &c = choices[i];
        return gain(c) / c.levels[0].cost();
    };
    std::priority_queue<Offer> offers;
    int revision = 0;
    for (auto &c : choices)
        if (c.mandatory && sol.triangles + c.levels[0].cost() <= sol.budget)
            apply(c, 1);
    // Allocate a protected seed set by spatial region before marginal gains.
    // Broad posterior bins and small high-value frontal bins both participate.
    const int regionalLimit = sol.triangles + (sol.budget - sol.triangles) * 2 / 5;
    for (int round = 0; round < 8 && sol.triangles < regionalLimit; ++round)
        for (int region = 0; region < 7; ++region) {
            int winner = -1;
            double best = 0;
            for (int j = 0; j < int(choices.size()); ++j) {
                auto &c = choices[j];
                auto &r = c.levels[0];
                if (c.selected >= 0 || sol.triangles + r.cost() > regionalLimit)
                    continue;
                const auto pos = (sample(r, .6f) - O) * (1 / R);
                std::string_view role = r.role;
                int category = role == "Ahoge"    ? 0
                               : role == "Fringe" ? 1
                               : pos.x > .52f     ? 2
                               : pos.z > .64f     ? 3
                               : pos.x < -.64f    ? 4
                               : pos.y < 0        ? 5
                                                  : 6;
                if (category != region || (region == 0 && round > 0) || (region != 1 && round >= 4))
                    continue;
                double value = density(j) * (1 + std::min(1.f, r.length / R));
                if (value > best) {
                    best = value;
                    winner = j;
                }
            }
            if (winner >= 0) {
                choices[winner].mandatory = true;
                apply(choices[winner], 1);
            }
        }
    for (int i = 0; i < int(choices.size()); ++i)
        if (choices[i].selected < 0)
            offers.push({density(i), i, revision});
    // Leave room for adaptive rail refinement and short concealed seam supports.
    int reserve = (sol.budget - sol.triangles) / (sol.budget >= 12000 ? 5 : 35);
    const int card_limit = std::clamp(38 + (sol.budget - 5000) / 420, 38, 56) - int(hanging.size());
    int count = int(std::ranges::count_if(choices, [](auto &c) { return c.selected >= 0; }));
    while (!offers.empty() && count < card_limit) {
        auto e = offers.top();
        offers.pop();
        auto &c = choices[e.id];
        if (sol.triangles + c.levels[0].cost() > sol.budget - reserve)
            continue;
        if (e.revision != revision) {
            offers.push({density(e.id), e.id, revision});
            continue;
        }
        if (e.gain <= 0)
            break;
        apply(c, 1);
        ++revision;
        ++count;
    }
    for (auto &c : choices)
        if (c.selected == 0 && !c.mandatory) {
            apply(c, -1);
            double best = gain(c);
            Choice *target = &c;
            for (auto &q : choices)
                if (q.selected < 0 && sol.triangles + q.levels[0].cost() <= sol.budget - reserve) {
                    double v = gain(q);
                    if (v > best + 1e-6) {
                        best = v;
                        target = &q;
                    }
                }
            if (target != &c)
                ++sol.swaps;
            apply(*target, 1);
        }
    for (;;) {
        double best = 0;
        Choice *next = nullptr;
        for (auto &c : choices)
            if (c.selected >= 0 && c.selected + 1 < int(c.levels.size())) {
                auto &l = c.levels[c.selected], &h = c.levels[c.selected + 1];
                if (sol.triangles + h.cost() - l.cost() > sol.budget - sol.budget / 14)
                    continue;
                double v = c.quality * (1 + l.turn / 18.) * (l.length / R) / (l.cost() * l.cost());
                if (v > best) {
                    best = v;
                    next = &c;
                }
            }
        if (!next)
            break;
        sol.triangles -= next->levels[next->selected].cost();
        sol.triangles += next->levels[++next->selected].cost();
    }
    sol.ribbons = std::move(hanging);
    for (auto &c : choices)
        if (c.selected >= 0) {
            metrics(c.levels[c.selected], s);
            sol.ribbons.push_back(std::move(c.levels[c.selected]));
        }
    auto target = sol.ribbons.size();
    ownership(sol, s);
    // Refill exposed source demand with fitted exterior locks. Preserve the
    // chosen LOD of admitted parents so their contacts remain on a triangle.
    auto admitted = sol.ribbons.size();
    if (admitted && admitted < target && sol.triangles < sol.budget) {
        const int remaining_fringe = fringe_limit - int(std::ranges::count_if(sol.ribbons, [](const auto &r) {
            return std::string_view(r.role).ends_with("Fringe");
        }));
        std::vector<Choice *> remaining;
        // Reserve measured shared cuts and raised accents for primary selection.
        for (auto &c : choices) {
            std::string_view role = c.levels.front().role;
            auto &r = c.levels.front();
            const bool observed = r.terminal_state == Endpoint::ObservedApex || r.terminal_state == Endpoint::ObservedRound;
            const bool rooted = r.root_state == Endpoint::CrownRoot || r.root_state == Endpoint::PartRoot;
            if (c.selected < 0 && role != "Ahoge" && role != "BraidBead" &&
                (!role.ends_with("Fringe") || (remaining_fringe > 0 && observed)) &&
                (observed || rooted) && gain(c) > .004)
                remaining.push_back(&c);
        }
        std::stable_sort(remaining.begin(), remaining.end(), [&](auto x, auto y) {
            bool a0 = x->levels[0].terminal_state != Endpoint::Unresolved;
            bool b0 = y->levels[0].terminal_state != Endpoint::Unresolved;
            return a0 != b0 ? a0 : gain(*x) > gain(*y);
        });
        int fringe_offers = 0;
        for (auto c : remaining) {
            if (sol.ribbons.size() >= admitted + 3 * (target - admitted))
                break;
            if (fringe(*c) && ++fringe_offers > remaining_fringe)
                continue;
            sol.ribbons.push_back(std::move(c->levels.front()));
        }
        ownership(sol, s, admitted, target);
        for (size_t i = admitted; i < sol.ribbons.size(); ++i) {
            const auto state = sol.ribbons[i].terminal_state;
            sol.exterior_promotions += state == Endpoint::ObservedApex || state == Endpoint::ObservedRound;
        }
    }
    // Fix missing contacts only after the existing selection, preserving accepted
    // hero cards, shared rims, and their contact triangles.
    if (sol.ribbons.size() < target && sol.triangles < sol.budget * 9 / 10) {
        std::set<int> present;
        for (const auto &r : sol.ribbons)
            present.insert(r.id);
        std::vector<Choice *> recovery;
        for (auto &c : choices) {
            auto &r = c.levels.front();
            // A moved-out LOD carries its ID but has no rings.
            if (r.rings.empty() || present.contains(r.id) || !r.apex ||
                r.root_state != Endpoint::Unresolved || r.rim >= 0 || r.braid_band >= 0 ||
                std::string_view(r.role) == "Ahoge" || std::string_view(r.role).ends_with("Fringe") ||
                std::string_view(r.role) == "BraidBead" || r.length < .93f * R ||
                (r.terminal_state != Endpoint::ObservedApex && r.terminal_state != Endpoint::ObservedRound))
                continue;
            if (std::ranges::any_of(sol.crossings, [&](const auto &q) { return q.first == r.id || q.second == r.id; }))
                continue;
            recovery.push_back(&c);
        }
        std::stable_sort(recovery.begin(), recovery.end(), [&](auto x, auto y) { return gain(*x) > gain(*y); });
        const int stop = sol.budget;
        for (auto *c : recovery) {
            if (sol.ribbons.size() >= target || stop - sol.triangles < 62)
                break;
            auto candidate = c->levels.front();
            if (!extend_to_root(candidate, a))
                continue;
            if (candidate.cost() > stop - sol.triangles)
                continue;
            metrics(candidate, s);
            if (candidate.surface_error > .14f || !supported_aperture(candidate, s))
                continue;
            sol.triangles += candidate.cost();
            ++sol.recovered_roots;
            sol.ribbons.push_back(std::move(candidate));
        }
    }
    std::map<int, const FittedRibbon *> selected;
    for (auto &r : sol.ribbons)
        selected[r.id] = &r;
    for (auto &q : sol.crossings)
        if (selected.contains(q.first) && selected.contains(q.second)) {
            ++sol.orders;
            auto sep = sample(*selected[q.first], q.u) - sample(*selected[q.second], q.v);
            if (q.sign * dot(sep, q.axis) <= 0)
                ++sol.inversions;
        }
}
} // namespace bed
void solve_coverage(const StructuralAnalysis &a, const WlrEvidenceGraph &g, int budget, WlrSolution &sol, bool opaque) {
    sol.budget = budget;
    auto enabled = [](const char *name) {
        const char *flag = std::getenv(name);
        return flag && std::string_view(flag) == "1";
    };
    sol.skip_base = enabled("AH_WLR_SKIP_BASE");
    sol.only_base = !sol.skip_base && enabled("AH_WLR_ONLY_BASE");
    if (opaque && !sol.skip_base) {
        sol.scalp = bed::scalp_shell(a.source, budget);
        sol.triangles += int(sol.scalp.faces.size());
    }
    // Reserve the scalp and the interior curtain before allocating exterior locks.
    sol.budget = sol.skip_base ? budget : budget * 82 / 100;
    bed::select(a, g, sol);
    bed::widen_forehead(a.source, sol);
    bed::finish_crown(a.source, sol, false);
    sol.budget = budget;
    bed::cover_exposed(a, sol);
    bed::finish_crown(a.source, sol, true);
    bed::fill_crown_seams(a.source, sol);
    if (sol.skip_base) {
        for (auto &r : sol.bed)
            sol.triangles -= r.cost();
        sol.bed.clear();
    } else if (sol.only_base) {
        for (auto &r : sol.ribbons)
            sol.triangles -= r.cost();
        sol.ribbons.clear();
    }
}

void dump_solution(const char *path, const SourceAnalysis &s, const WlrSolution &sol) {
    std::ofstream out;
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out.open(path);
    out.imbue(std::locale::classic());
    out << std::setprecision(17) << std::boolalpha;
    auto xyz = [&](auto v) { out << '[' << v.x << ',' << v.y << ',' << v.z << ']'; };
    auto list = [&](const auto &items, auto write) {
        out << '[';
        bool first = true;
        for (auto &v : items) {
            if (!first)
                out << ',';
            first = false;
            write(v);
        }
        out << ']';
    };
    out << "{\"schema\":\"wlr-b2-1\",\"origin_world\":";
    xyz(s.frame.origin_world);
    out << ",\"world_units_per_canonical_unit\":" << s.frame.world_units_per_canonical_unit
        << ",\"front_axis\":" << int(s.frame.front_axis) << ",\"skull_radius\":" << s.cranial.skull_radius
        << ",\"head_center\":";
    xyz(s.cranial.head_center);
    out << std::setprecision(9) << ",\"budget\":" << sol.budget << ",\"total_triangles\":" << sol.triangles
        << ",\"only_base\":" << sol.only_base << ",\"skip_base\":" << sol.skip_base << ",\"rejected_roots\":" << sol.rejected_roots
        << ",\"exclusion_rejections\":" << sol.exclusion_rejections
        << ",\"visible_links\":" << sol.visible_links << ",\"rejected_terminals\":" << sol.rejected_terminals
        << ",\"bed_count\":" << sol.bed.size() << ",\"outer_count\":" << sol.ribbons.size() << ",\"rim_curves\":";
    list(sol.rims, [&](auto &r) {
        out << "{\"blunt\":" << r.blunt << ",\"points\":";
        list(r.points, xyz);
        out << '}';
    });
    auto card = [&](const FittedRibbon &r, const BedStrip *support) {
        out << "{\"id\":" << r.id << ",\"role\":\"" << r.role << "\",\"terminal_kind\":\""
            << (r.terminal == End::blunt     ? "blunt"
                : r.terminal == End::rounded ? "rounded"
                                             : "pointed")
            << "\",\"ring_count\":" << r.rings.size() << ",\"tri_cost\":" << r.cost() << ",\"rings\":";
        list(r.rings, [&](auto &ring) { list(ring, xyz); });
        out << ",\"tip_apex\":";
        if (r.apex)
            xyz(*r.apex);
        else
            out << "null";
        out << ",\"centerline\":";
        list(r.rings, [&](auto &ring) { xyz(bed::center(ring)); });
        out << ",\"w_profile\":";
        list(r.rings, [&](auto &ring) { out << bed::width(ring); });
        out << ",\"max_rail_turn_deg\":" << r.turn << ",\"surface_p95_err_R\":" << r.surface_error
            << ",\"rim_err_R\":" << r.rim_error << ",\"max_J\":" << r.spike << ",\"rim_id\":" << r.rim
            << ",\"rim_interval\":[" << r.rim_lo << ',' << r.rim_hi << "],\"bundle\":" << r.bundle
            << ",\"braid_band\":" << r.braid_band << ",\"root_state\":\"" << endpoint_name(r.root_state)
            << "\",\"terminal_state\":\"" << endpoint_name(r.terminal_state) << "\",\"broad_root\":" << bed::broad(r)
            << ",\"hanging_chart\":" << r.hanging << ",\"visible_links\":" << r.continuations << ",\"parent_id\":";
        if (r.root_state == Endpoint::ParentContinuation || r.root_state == Endpoint::ConcealedRoot)
            out << r.parent;
        else
            out << "null";
        out << ",\"root_extension_R\":" << r.root_extension << ",\"root_shift_R\":" << r.root_shift << ",\"root_contact_gap_R\":";
        if (r.contact_gap < 0)
            out << "null";
        else
            out << r.contact_gap;
        out << ",\"terminal_support_id\":";
        if (r.terminal_gap < 0)
            out << "null";
        else
            out << r.terminal_support;
        out << ",\"terminal_support_gap_R\":";
        if (r.terminal_gap < 0)
            out << "null";
        else
            out << r.terminal_gap;
        out << ",\"crown_feature\":" << (std::string_view(r.role) == "Ahoge");
        if (support)
            out << ",\"owner_id\":" << support->owner << ",\"neighbor_id\":" << support->neighbor;
        out << '}';
    };
    out << ",\"bed_strips\":";
    list(sol.bed, [&](const BedStrip &r) { card(r, &r); });
    out << ",\"scalp_shell\":{\"points\":";
    list(sol.scalp.points, xyz);
    out << ",\"faces\":";
    list(sol.scalp.faces, [&](const auto &f) { list(f, [&](unsigned i) { out << i; }); });
    out << '}';
    out << ",\"outer_ribbons\":";
    list(sol.ribbons, [&](const FittedRibbon &r) { card(r, nullptr); });
    unsigned raised = 0, attached = 0, body_parents = 0;
    float worst = 0;
    for (auto &r : sol.ribbons)
        if (std::string_view(r.role) == "Ahoge") {
            ++raised;
            if (r.contact_gap >= 0 && r.contact_gap <= 1e-5f)
                ++attached;
            if (r.root_state == Endpoint::ParentContinuation)
                ++body_parents;
            worst = std::max(worst, r.contact_gap);
        }
    out << ",\"crown_attachment\":{\"features\":" << raised << ",\"attached_before_base_filter\":" << attached
        << ",\"body_parents\":" << body_parents << ",\"max_contact_gap_R\":";
    if (raised)
        out << worst;
    else
        out << "null";
    out << '}';
    std::set<int> ids;
    for (auto &r : sol.ribbons)
        ids.insert(r.id);
    std::vector<Crossing> orders;
    for (auto &q : sol.crossings)
        if (ids.contains(q.first) && ids.contains(q.second))
            orders.push_back(q);
    out << ",\"crossings\":";
    list(orders, [&](auto &q) {
        out << "{\"first\":" << q.first << ",\"second\":" << q.second << ",\"u\":" << q.u << ",\"v\":" << q.v
            << ",\"sigma\":" << q.sign << ",\"axis\":";
        xyz(q.axis);
        out << '}';
    });
    const auto floating = std::ranges::count_if(sol.ribbons, [](const auto &r) {
        return r.hanging && r.root_state == Endpoint::Unresolved;
    });
    out << ",\"admission\":{\"fitted_candidates\":" << sol.fitted_candidates << ",\"lod_candidates\":" << sol.lod_candidates
        << ",\"root_no_contact\":" << sol.root_no_contact << ",\"root_refit_failures\":" << sol.root_refit_failures
        << ",\"root_order_failures\":" << sol.root_order_failures << ",\"terminal_refit_failures\":" << sol.terminal_refit_failures
        << ",\"recovered_roots\":" << sol.recovered_roots
        << ",\"hanging_root_extensions\":" << sol.hanging_root_extensions << ",\"hanging_root_rejections\":" << sol.hanging_root_rejections
        << ",\"hanging_budget_rejections\":" << sol.hanging_budget_rejections
        << ",\"bed_route_rejections\":" << sol.bed_route_rejections << ",\"bed_clearance_rejections\":" << sol.bed_clearance_rejections
        << ",\"bed_collision_rejections\":" << sol.bed_collision_rejections << '}';
    out << ",\"envelope\":{\"cells\":" << sol.envelope_cells << ",\"bald_cells\":" << sol.bald_cells
        << ",\"uncovered_pct\":" << (sol.envelope_area > 0 ? 100 * sol.uncovered_area / sol.envelope_area : 0)
        << ",\"guillotine_or_floating_square_roots\":" << floating << '}';
    out << ",\"coverage_cert\":{\"required_cells\":" << sol.required << ",\"uncovered_cells\":" << sol.uncovered
        << ",\"concealment_rejections\":" << sol.concealed_rejections
        << ",\"exterior_promotions\":" << sol.exterior_promotions
        << ",\"braid_order_violations\":" << sol.inversions
        << ",\"crossings_checked\":" << sol.orders << ",\"swaps\":" << sol.swaps << "}}\n";
    out.close();
}
} // namespace mtg::wlr
#endif
