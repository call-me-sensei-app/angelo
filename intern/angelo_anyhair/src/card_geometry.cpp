#include "groom_internal.hpp"
#include "card_wlr.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <map>
#include <numbers>
#include <numeric>
#include <queue>
#include <tuple>

namespace mtg {
namespace {
constexpr unsigned layer_count = 3;
constexpr unsigned max_columns = 4;
constexpr unsigned max_rows = 24;
constexpr float degrees = std::numbers::pi_v<float> / 180.f;
constexpr std::uint32_t no_route = std::numeric_limits<std::uint32_t>::max();

Vec3f operator+(Vec3f a, Vec3f b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
Vec3f operator-(Vec3f a, Vec3f b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
Vec3f operator*(Vec3f v, float s) { return {v.x * s, v.y * s, v.z * s}; }
float dot(Vec3f a, Vec3f b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
Vec3f cross(Vec3f a, Vec3f b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
float length(Vec3f v) { return std::sqrt(dot(v, v)); }
Vec3f unit(Vec3f v) { const float n = length(v); return n > 1e-12f ? v * (1.f / n) : Vec3f{}; }
Vec3f project(Vec3f v, Vec3f n) { return v - n * dot(v, n); }
float ramp(float x) { x = std::clamp(x, 0.f, 1.f); return x * x * (3.f - 2.f * x); }

std::uint32_t hash(std::uint32_t x) {
    x ^= x >> 16;
    x *= 0x7feb352du;
    x ^= x >> 15;
    x *= 0x846ca68bu;
    return x ^ (x >> 16);
}
float random(std::uint32_t seed) { return float(hash(seed) >> 8) * (1.f / 16777216.f); }

struct Tile {
    unsigned x0, x1, y0, y1; // half-open pixel rectangle in bottom-up storage
};
Tile tile_rect(const CardSolveOptions &o, unsigned id) {
    const unsigned gx = std::max(4u, o.atlas_width / 128), gy = std::max(4u, o.atlas_height / 128);
    return {id * o.atlas_width / AH_CARD_TILE_COUNT_V1 + gx,
            (id + 1) * o.atlas_width / AH_CARD_TILE_COUNT_V1 - gx, gy, o.atlas_height - gy};
}

struct Candidate {
    std::uint32_t curve, route, random_key;
    unsigned layer, priority, flags;
    bool undercoat;
    std::array<std::uint32_t, 9> coverage{};
    unsigned coverage_count{};
};
struct Node {
    Vec3f center;
    SurfaceHit hit;
    float arc;
};
struct Section {
    const Node *node;
    Vec3f tangent, lateral, outward;
    float left, right, thickness, arch;
    bool plume;
};

using SpatialCell = std::array<int, 3>;
SpatialCell spatial_cell(Vec3f p, float size) {
    const auto bin = [=](float x) { return int(std::clamp(std::floor(double(x) / size), -1e9, 1e9)); };
    return {bin(p.x), bin(p.y), bin(p.z)};
}

struct LockStation {
    Vec3f position, tangent, normal;
    LockId lock;
};
using LockGrid = std::map<SpatialCell, std::vector<LockStation>>;

struct FitContext {
    const MeshView &mesh;
    const SourceAnalysis &a;
    const FlowAndFeatures &flow;
    const SolveOptions &solve;
    const GroomDraft &draft;
    const CardWitnesses &witnesses;
    const CardSolveOptions &cards;
    const LockGrid &locks;
    float mm, clearance, lock_cell_size;
    unsigned columns;
};

std::span<const DraftPoint> visible(const GroomDraft &d, const DraftCurve &c) {
    if (c.points.count < 3 || c.scalp_gather_end >= c.points.count - 2)
        return {};
    return std::span(d.points).subspan(c.points.first + c.scalp_gather_end, c.points.count - c.scalp_gather_end);
}

LockGrid index_locks(const GroomDraft &draft, float cell_size) {
    LockGrid grid;
    for (std::uint32_t i = 0; i < draft.guide_curve_count; ++i) {
        const auto &curve = draft.curves[i];
        const auto shaft = visible(draft, curve);
        if (shaft.size() < 3 || curve.stem_routed)
            continue;
        auto last = shaft.front().sample.position;
        for (std::size_t j = 1; j + 1 < shaft.size(); ++j) {
            const auto &p = shaft[j].sample;
            if (j != 1 && length(p.position - last) < .34f * cell_size)
                continue;
            const auto t = unit(shaft[j+1].sample.position - shaft[j-1].sample.position);
            if (length(p.outward) < .5f || length(t) < .5f)
                continue;
            grid[spatial_cell(p.position, cell_size)].push_back({p.position, t, p.outward, curve.lock_id});
            last = p.position;
        }
    }
    return grid;
}

// Triangle intersection against the BVH leaf geometry, including coplanar
// contact and barrier facets that enter the interior between the card edges.
using Tri = std::array<Vec3f, 3>;
bool overlaps(const Aabb &a, const Aabb &b, float epsilon) {
    return a.min.x <= b.max.x + epsilon && b.min.x <= a.max.x + epsilon &&
           a.min.y <= b.max.y + epsilon && b.min.y <= a.max.y + epsilon &&
           a.min.z <= b.max.z + epsilon && b.min.z <= a.max.z + epsilon;
}
Aabb bounds(const Tri &t) {
    return {{std::min({t[0].x, t[1].x, t[2].x}), std::min({t[0].y, t[1].y, t[2].y}), std::min({t[0].z, t[1].z, t[2].z})},
            {std::max({t[0].x, t[1].x, t[2].x}), std::max({t[0].y, t[1].y, t[2].y}), std::max({t[0].z, t[1].z, t[2].z})}};
}
bool triangles_touch(const Tri &a, const Tri &b, float epsilon) {
    const Tri ae{a[1]-a[0], a[2]-a[1], a[0]-a[2]}, be{b[1]-b[0], b[2]-b[1], b[0]-b[2]};
    const auto an = unit(cross(ae[0], ae[1])), bn = unit(cross(be[0], be[1]));
    const auto separates = [&](Vec3f axis) {
        axis = unit(axis);
        const std::array av{0.f, dot(a[1]-a[0], axis), dot(a[2]-a[0], axis)};
        const std::array bv{dot(b[0]-a[0], axis), dot(b[1]-a[0], axis), dot(b[2]-a[0], axis)};
        const auto [amin, amax] = std::minmax_element(av.begin(), av.end());
        const auto [bmin, bmax] = std::minmax_element(bv.begin(), bv.end());
        return *amax + epsilon < *bmin || *bmax + epsilon < *amin;
    };
    if (separates(an) || separates(bn))
        return false;
    for (const auto x : ae)
        for (const auto y : be)
            if (separates(cross(x, y)))
                return false;
    if (std::abs(dot(an, bn)) > .9999f) {
        for (const auto x : ae)
            if (separates(cross(an, x)))
                return false;
        for (const auto y : be)
            if (separates(cross(bn, y)))
                return false;
    }
    return true;
}
bool barrier_touch(const Tri &tri, const Aabb &box, const CanonicalMesh &mesh,
                   const TriangleBvh &bvh, float epsilon, std::uint32_t i = 0, bool parallel_only = false) {
    if (bvh.nodes.empty())
        return false;
    const auto &node = bvh.nodes[i];
    if (!overlaps(node.bounds, box, epsilon))
        return false;
    if (!node.count)
        return barrier_touch(tri, box, mesh, bvh, epsilon, node.first, parallel_only) ||
               barrier_touch(tri, box, mesh, bvh, epsilon, node.first + 1, parallel_only);
    for (std::uint32_t p = node.first; p < node.first + node.count; ++p) {
        const auto &f = mesh.triangles[bvh.primitives[p]];
        const Tri t{mesh.vertices[f[0]], mesh.vertices[f[1]], mesh.vertices[f[2]]};
        if (!overlaps(bounds(t), box, epsilon))
            continue;
        if (parallel_only) {
            const auto n = unit(cross(tri[1] - tri[0], tri[2] - tri[0]));
            const auto m = unit(cross(t[1] - t[0], t[2] - t[0]));
            if (std::abs(dot(n, m)) < .9998f)
                continue;
        }
        if (triangles_touch(tri, t, epsilon))
            return true;
    }
    return false;
}
// The fitted head uses an ellipsoidal signed gap. Scale its radii to one
// and minimize the squared distance to the triangle over its whole domain.
float fitted_head_distance_squared(const CranialFit &head, const Tri &tri) {
    const auto to_unit_head = [&](Vec3f p) {
        const auto d = p - head.head_center;
        return Vec3f{d.x / head.head_radii.x, d.y / head.head_radii.y, d.z / head.head_radii.z};
    };
    const Tri p{to_unit_head(tri[0]), to_unit_head(tri[1]), to_unit_head(tri[2])};
    const Tri e{p[1]-p[0], p[2]-p[1], p[0]-p[2]};
    const auto n = unit(cross(e[0], e[1]));
    const float height = dot(p[0], n);
    const auto foot = n * height;
    if (dot(n, n) > .5f && dot(cross(e[0], foot-p[0]), n) >= 0.f &&
        dot(cross(e[1], foot-p[1]), n) >= 0.f && dot(cross(e[2], foot-p[2]), n) >= 0.f)
        return height * height;
    float nearest = std::numeric_limits<float>::infinity();
    for (unsigned i = 0; i < 3; ++i) {
        const float t = std::clamp(-dot(p[i], e[i]) / std::max(1e-18f, dot(e[i], e[i])), 0.f, 1.f);
        const auto v = p[i] + e[i] * t;
        nearest = std::min(nearest, dot(v,v));
    }
    return nearest;
}

bool safe_triangle(const FitContext &ctx, const Tri &tri) {
    const auto &a = ctx.a;
    const float epsilon = .003f * ctx.mm;
    const auto radii = a.cranial.head_radii;
    const float radius_limit = 1.f + (ctx.clearance - epsilon) / std::min({radii.x, radii.y, radii.z});
    if (fitted_head_distance_squared(a.cranial, tri) < radius_limit * radius_limit)
        return false;
    const auto box = bounds(tri);
    if (barrier_touch(tri, box, a.scalp.mesh, a.scalp.bvh, epsilon) ||
        barrier_touch(tri, box, a.mesh, a.cavity_barrier_bvh, epsilon))
        return false;
    if (a.explicit_head && barrier_touch(tri, box, a.explicit_head->mesh, a.explicit_head->bvh, epsilon))
        return false;
    for (unsigned i = 0; i < 3; ++i)
        if (solid_gap(a, (tri[i] + tri[(i + 1) % 3]) * .5f) < ctx.clearance)
            return false;
    return solid_gap(a, (tri[0] + tri[1] + tri[2]) * (1.f / 3.f)) >= ctx.clearance;
}

std::optional<SurfaceHit> center_witness(const FitContext &ctx, const DraftCurve &curve,
                                         const PathSample &sample) {
    const auto &a = ctx.a;
    auto component = curve.source_component;
    if (sample.support.face >= 0 && a.faces[sample.support.face].classification == FaceClass::exterior)
        component = a.faces[sample.support.face].component;
    if (component < 0 || length(sample.outward) < .5f)
        return {};
    const float reach = ctx.mm * (curve.stem_routed ? 14.f : 9.f);
    auto hit = nearest_exterior(a, sample.position, reach, {sample.outward, .48f, component, invalid_id, {}});
    if (!hit)
        return {};
    const float signed_gap = dot(sample.position - hit->position, hit->normal);
    if (signed_gap < -ctx.mm * (curve.stem_routed ? 7.f : 3.4f))
        return {};
    // The outward-to-inward cast must reach the same sheet first.
    const float test = std::max(signed_gap + .25f * ctx.mm, .75f * ctx.mm);
    const auto first = ray_cast(a.mesh, a.exterior_bvh, hit->position + hit->normal * test,
                                hit->normal * -1.f, test + .5f * ctx.mm);
    if (!first || dot(first->normal, hit->normal) < .48f ||
        a.faces[first->ref.face].component != component || length(first->position - hit->position) > ctx.mm)
        return {};
    return hit;
}

bool on_upper_dome(const SourceAnalysis &a, Vec3f p) {
    const auto d = p - a.cranial.head_center;
    const auto r = a.cranial.skull_radius;
    return d.z > .05f * r && dot(d, d) < 2.3f * r * r;
}

float crown_bank(const SourceAnalysis &a, Vec3f p) {
    return on_part(a, p) ? a.parting.distance(p) : 0.f;
}

std::optional<SurfaceHit> lateral_witness(const FitContext &ctx, const Section &s, float offset) {
    const auto &hit = s.node->hit;
    const auto &a = ctx.a;
    const auto component = a.faces[hit.ref.face].component;
    const auto target = hit.position + s.lateral * offset;
    const bool dome = on_upper_dome(a, hit.position) && raised_region(a, ctx.flow, hit.ref.face) < 0;
    const float reach = ctx.mm * (dome ? 5.f : 2.8f);
    auto h = nearest_exterior(a, target, reach, {hit.normal, .46f, component, invalid_id, {}});
    if (dome) {
        const auto radial = unit(target - a.cranial.head_center);
        const auto outer = ray_cast(a.mesh, a.exterior_bvh, target + radial * (7.f * ctx.mm), radial * -1.f, 14.f * ctx.mm);
        if (outer && dot(outer->normal, hit.normal) > .46f && dot(outer->normal, radial) > .25f &&
            raised_region(a, ctx.flow, outer->ref.face) < 0 && !crosses_part(a, hit.position, outer->position) &&
            !aperture_zone(a, outer->position) && !crosses_cavity(a, target, outer->position))
            return outer;
        if (!h)
            h = nearest_exterior(a, target, reach, {hit.normal, .64f, invalid_id, invalid_id, {}});
    }
    if (!h || crosses_part(a, hit.position, h->position) ||
        (dome && raised_region(a, ctx.flow, h->ref.face) >= 0))
        return {};
    const auto delta = h->position - target;
    if (std::abs(dot(delta, s.lateral)) > (.56f * ctx.mm + .18f * std::abs(offset)) ||
        std::abs(dot(delta, s.tangent)) > 1.8f * ctx.mm)
        return {};
    // Authored strips supply their own longitudinal chart and never
    // construct the volume solver's face flow. Use their measured tangent.
    if (!ctx.flow.flow.empty()) {
        const auto &flow = ctx.flow.flow[h->ref.face];
        if (flow.coherence > .65f && std::abs(dot(s.tangent, flow.tangent_axis)) < .36f)
            return {};
    }
    const float probe = 1.25f * ctx.mm;
    const auto top = ray_cast(a.mesh, a.exterior_bvh, h->position + h->normal * probe,
                              h->normal * -1.f, 1.6f * probe);
    if (!top || dot(top->normal, hit.normal) < .48f ||
        a.faces[top->ref.face].component != a.faces[h->ref.face].component ||
        length(top->position - h->position) > .5f * ctx.mm)
        return {};
    return h;
}

std::pair<float, float> shingle_width(const FitContext &ctx, const Section &s, const Candidate &candidate) {
    const auto &curve = ctx.draft.curves[candidate.curve];
    const auto p = s.node->hit.position;
    const auto cell = spatial_cell(p, ctx.lock_cell_size);
    const float mm = ctx.mm;
    float left = 19.f * mm, right = 19.f * mm;
    for (int x = -1; x <= 1; ++x)
        for (int y = -1; y <= 1; ++y)
            for (int z = -1; z <= 1; ++z) {
                const auto it = ctx.locks.find({cell[0]+x, cell[1]+y, cell[2]+z});
                if (it == ctx.locks.end())
                    continue;
                for (const auto &station : it->second) {
                    if (station.lock == curve.lock_id || dot(station.normal, s.outward) < .60f ||
                        std::abs(dot(station.tangent, s.tangent)) < .65f || crosses_part(ctx.a, p, station.position))
                        continue;
                    const auto delta = station.position - p;
                    const float side = dot(delta, s.lateral);
                    if (std::abs(side) > 3.f * mm && std::abs(dot(delta, s.tangent)) < 7.f * mm &&
                        std::abs(dot(delta, s.outward)) < 6.f * mm) {
                        auto &pitch = side < 0.f ? left : right;
                        pitch = std::min(pitch, std::abs(side));
                    }
                }
            }
    const bool base = candidate.layer == AH_CARD_LAYER_BASE;
    const auto width = [=](float pitch) {
        return std::max((base ? 12.5f : 9.2f) * mm, pitch * (base ? .94f : .78f) + 2.f * mm);
    };
    return {width(left), width(right)};
}

void measure_section(const FitContext &ctx, Section &s, std::span<const CardSectionWitness> plume,
                     float limit_left, float limit_right) {
    const auto &hit = s.node->hit;
    const float mm = ctx.mm;
    const CardSectionWitness *best = nullptr;
    float nearest = std::max(limit_left, limit_right) + 5.f * mm;
    for (const auto &w : plume) {
        const auto delta = hit.position - w.sample.position;
        const float distance = .35f * length(delta) + std::abs(dot(delta, w.tangent));
        if (distance < nearest && std::abs(dot(w.tangent, s.tangent)) > .7f &&
            std::abs(dot(w.axis, s.lateral)) > .65f && dot(w.sample.outward, hit.normal) > .25f) {
            best = &w;
            nearest = distance;
        }
    }
    if (best) {
        const float origin = dot(hit.position - best->sample.position, best->axis);
        const float sign = dot(best->axis, s.lateral);
        if (origin > best->left - .5f * mm && origin < best->right + .5f * mm) {
            const float a = (best->left - origin) / sign, b = (best->right - origin) / sign;
            limit_left = std::min(limit_left, std::max(0.f, -std::min(a,b)));
            limit_right = std::min(limit_right, std::max(0.f, std::max(a,b)));
            s.thickness = best->thickness;
            s.plume = true;
        }
    }
    if (s.thickness <= .25f * mm) {
        const auto second = ray_cast(ctx.a.mesh, ctx.a.exterior_bvh, hit.position - hit.normal * (.12f * mm),
                                     hit.normal * -1.f, 16.f * mm, hit.ref.face);
        if (second && second->distance > .2f * mm && dot(hit.normal, second->normal) < -.55f &&
            ctx.a.faces[second->ref.face].component == ctx.a.faces[hit.ref.face].component)
            s.thickness = second->distance + .12f * mm;
    }
    const auto measure_side = [&](float limit, float sign) {
        float inside = 0.f, sag = 0.f;
        const auto test = [&](float width) {
            const auto h = lateral_witness(ctx, s, sign * width);
            if (!h)
                return false;
            inside = width;
            sag = -dot(h->position - hit.position, s.outward);
            return true;
        };
        for (unsigned step = 1; step <= 4; ++step) {
            const float w = limit * (.25f * float(step));
            if (!test(w)) {
                float outside = w;
                for (unsigned j = 0; j < 3; ++j) {
                    const float trial = (inside + outside) * .5f;
                    if (!test(trial))
                        outside = trial;
                }
                break;
            }
        }
        return std::pair{inside, sag};
    };
    const auto [left, left_sag] = measure_side(limit_left, -1.f);
    const auto [right, right_sag] = measure_side(limit_right, 1.f);
    s.left = left;
    s.right = right;
    const float narrow = std::min(left, right);
    // Open sheets expose sag but no thickness. Use a bounded fold and tag it.
    const float depth_limit = s.thickness > .25f * mm ? std::max(.27f * narrow, .56f * s.thickness) : .48f * narrow;
    s.arch = std::min({.57f * narrow, depth_limit, std::max(.31f * narrow, .22f * narrow + .5f * (left_sag + right_sag))});
}


struct FittedCard {
    std::vector<AhCardVertexV1> vertices;
    std::vector<std::uint32_t> indices;
    unsigned tile{}, flags{};
    Vec3f root, mid;
    std::vector<Vec3f> coverage_samples;
};

std::vector<Node> supported_shaft(const FitContext &ctx, const Candidate &candidate) {
    const auto &curve = ctx.draft.curves[candidate.curve];
    std::vector<Node> current, best;
    const auto seal = [&] {
        if (current.size() >= 3 && (best.empty() || current.back().arc > best.back().arc))
            best.swap(current);
        current.clear();
    };
    const float mm = ctx.mm;
    const float jitter = .16f * (random(candidate.random_key) - .5f);
    constexpr std::array base_height{.36f, 1.55f, 3.10f};
    std::optional<Vec3f> previous_authored;
    for (const auto &point : visible(ctx.draft, curve)) {
        const float authored_spacing = previous_authored ? length(point.sample.position - *previous_authored) : 0.f;
        previous_authored = point.sample.position;
        const auto hit = center_witness(ctx, curve, point.sample);
        if (!hit || (candidate.undercoat && aperture_zone(ctx.a, hit->position))) {
            seal();
            continue;
        }
        if (candidate.layer == AH_CARD_LAYER_BREAKUP && !(candidate.flags & AH_CARD_RANGE_STRUCTURAL) &&
            on_upper_dome(ctx.a, hit->position)) {
            const auto radial = unit(hit->position - ctx.a.cranial.head_center);
            const float reach = 22.f * mm;
            const auto outer = ray_cast(ctx.a.mesh, ctx.a.exterior_bvh, hit->position + radial * reach,
                                        radial * -1.f, reach + .4f * mm);
            if (outer && dot(outer->normal, radial) > .24f && outer->distance < reach - 3.5f * mm &&
                raised_region(ctx.a, ctx.flow, outer->ref.face) < 0) {
                seal();
                continue;
            }
        }
        const float height = base_height[candidate.layer] + .52f * (point.volume_depth - .5f) + jitter;
        auto p = hit->position + hit->normal * (height * mm);
        // A bounded normal lift can clear emergence. If it still fails, sever
        // the route here rather than lofting the missing interval.
        const float gap = solid_gap(ctx.a, p);
        if (gap < ctx.clearance)
            p = p + hit->normal * std::min(1.35f * mm, ctx.clearance - gap + .10f * mm);
        if (solid_gap(ctx.a, p) < ctx.clearance) {
            seal();
            continue;
        }
        if (!current.empty()) {
            const auto &prev = current.back();
            const float step = length(p - prev.center);
            if (step < .12f * mm)
                continue;
            if (ctx.a.faces[prev.hit.ref.face].component != ctx.a.faces[hit->ref.face].component ||
                dot(prev.hit.normal, hit->normal) < .18f || crosses_part(ctx.a, prev.center, p) ||
                crosses_cavity(ctx.a, prev.center, p) || step > std::max(10.f * mm, 1.8f * authored_spacing))
                seal();
        }
        const float arc = current.empty() ? 0.f : current.back().arc + length(p - current.back().center);
        current.push_back({p, *hit, arc});
    }
    seal();
    return best;
}

// Continue the first visible course toward its bank using only exterior hits.
// Draft transport points inside the head are outside this search domain.
void extend_emergence(const FitContext &ctx, const Candidate &candidate, std::vector<Node> &nodes) {
    if (candidate.undercoat || candidate.layer == AH_CARD_LAYER_BREAKUP ||
        (candidate.flags & AH_CARD_RANGE_STRUCTURAL) || nodes.size() < 4)
        return;
    const auto &a = ctx.a;
    auto last = nodes.front();
    if (!on_upper_dome(a, last.hit.position) || last.hit.normal.z < .13f)
        return;
    const float step = 2.7f * ctx.mm;
    const float height = dot(last.center - last.hit.position, last.hit.normal);
    auto direction = unit(project(last.hit.position - nodes[2].hit.position, last.hit.normal));
    std::vector<Node> prefix;
    for (unsigned j = 0; j < 8; ++j) {
        const float bank = crown_bank(a, last.hit.position);
        if (direction.z < .06f && (bank == 0.f || bank * direction.y >= 0.f))
            break;
        const auto target = last.hit.position + direction * step;
        const auto side = unit(target - a.cranial.head_center);
        const auto hit = ray_cast(a.mesh, a.exterior_bvh, target + side * (3.f * ctx.mm), side * -1.f, 6.f * ctx.mm);
        if (!hit || raised_region(a, ctx.flow, hit->ref.face) >= 0 || aperture_zone(a, hit->position) ||
            dot(last.hit.normal, hit->normal) < .73f || crosses_part(a, last.hit.position, hit->position) ||
            dot(hit->position - last.hit.position, direction) < .56f * step)
            break;
        const auto center = hit->position + hit->normal * height;
        if (solid_gap(a, center) < ctx.clearance || crosses_cavity(a, last.center, center))
            break;
        direction = transport_section(direction, last.hit.normal, hit->normal);
        if (!ctx.flow.flow.empty()) {
            const auto &flow = ctx.flow.flow[hit->ref.face];
            const float alignment = dot(flow.tangent_axis, direction);
            if (flow.coherence > .35f && std::abs(alignment) > .60f)
                direction = unit(direction + flow.tangent_axis * std::copysign(.16f, alignment));
        }
        last = {center, *hit, last.arc - length(center - last.center)};
        prefix.push_back(last);
    }
    nodes.insert(nodes.begin(), prefix.rbegin(), prefix.rend());
}

float chord_error(Vec3f p, Vec3f a, Vec3f chord, float length_squared) {
    const auto offset = p - a;
    const auto u = std::clamp(dot(offset, chord) / length_squared, 0.f, 1.f);
    return length(offset - chord * u);
}

std::vector<std::size_t> select_stations(const std::vector<Node> &nodes, float spacing,
                                        unsigned row_limit, float mm) {
    // Split by chord deviation or spacing. Tight curls retain more rows than
    // a straight span of the same length.
    std::vector<std::size_t> rows{0, nodes.size() - 1};
    while (rows.size() < std::min<std::size_t>(row_limit, nodes.size())) {
        std::size_t where = 0, chosen = 0;
        float error = rows.size() < 4 ? 0.f : 1.f;
        for (std::size_t i = 1; i < rows.size(); ++i) {
            const auto l = rows[i - 1], r = rows[i];
            if (r - l < 2)
                continue;
            const auto p = nodes[l].center, chord = nodes[r].center - p;
            const float denom = std::max(dot(chord, chord), 1e-16f);
            const float span = nodes[r].arc - nodes[l].arc;
            for (std::size_t j = l + 1; j < r; ++j) {
                const float deviation = chord_error(nodes[j].center, p, chord, denom);
                const float balance = 2.f * std::min(nodes[j].arc - nodes[l].arc, nodes[r].arc - nodes[j].arc) / span;
                const float score = std::max(deviation / (.48f * mm), span / spacing * balance);
                if (score > error) {
                    error = score;
                    where = i;
                    chosen = j;
                }
            }
        }
        if (!where)
            break;
        rows.insert(rows.begin() + where, chosen);
    }
    // A row cap limits density. It must never turn a tight hook into a
    // straight chord through the strand bundle just to exhaust the budget.
    for (std::size_t i = 1; i < rows.size(); ++i) {
        const auto p = nodes[rows[i-1]].center;
        const auto chord = nodes[rows[i]].center - p;
        const float denom = std::max(dot(chord, chord), 1e-16f);
        for (std::size_t j = rows[i-1] + 1; j < rows[i]; ++j)
            if (chord_error(nodes[j].center, p, chord, denom) > 1.6f * mm)
                return {};
    }
    return rows;
}

std::vector<Section> make_sections(const FitContext &ctx, const Candidate &candidate,
        const std::vector<Node> &nodes, std::span<const std::size_t> rows) {
    const auto &curve = ctx.draft.curves[candidate.curve];
    const float mm = ctx.mm;
    std::span<const CardSectionWitness> plume;
    if (curve.stem_routed && candidate.route < ctx.witnesses.size())
        plume = ctx.witnesses[candidate.route];
    Vec3f root_normal{};
    float pin_bank = 0.f;
    // Strip root patches carry barycentric pins but no smooth scalp
    // normals. In that case the measured surface drives the first section.
    if (curve.pin.triangle >= 0 && !ctx.a.scalp.vertex_normals.empty()) {
        const auto &scalp = ctx.a.scalp;
        const auto &t = scalp.mesh.triangles[curve.pin.triangle];
        root_normal = unit(scalp.vertex_normals[t[0]] * curve.pin.barycentric.x +
                           scalp.vertex_normals[t[1]] * curve.pin.barycentric.y +
                           scalp.vertex_normals[t[2]] * curve.pin.barycentric.z);
        pin_bank = crown_bank(ctx.a, scalp_pin_position(scalp, curve.pin));
    }
    const float bank = crown_bank(ctx.a, nodes.front().hit.position);
    constexpr std::array max_half_width{10.4f, 7.4f, 3.35f};
    const float width = max_half_width[candidate.layer] * mm * (.85f + .25f * random(candidate.random_key + 1));
    const bool shingle = candidate.layer < AH_CARD_LAYER_BREAKUP && !(candidate.flags & AH_CARD_RANGE_STRUCTURAL);
    std::vector<Section> out;
    out.reserve(rows.size());
    for (std::size_t j = 0; j < rows.size(); ++j) {
        const auto &node = nodes[rows[j]];
        const auto prev = j ? node.center - nodes[rows[j-1]].center : nodes[rows[1]].center - node.center;
        const auto next = j + 1 < rows.size() ? nodes[rows[j+1]].center - node.center : prev;
        const auto in = unit(prev), forward = unit(next);
        if (dot(in, forward) <= .02f)
            return {};
        const auto t = unit(in + forward);
        const auto reference = unit(project(node.hit.normal, t));
        Vec3f n = reference;
        if (j == 0) {
            const auto pin_hint = unit(project(root_normal, t));
            if (dot(reference, pin_hint) > .5f && bank * pin_bank >= 0.f)
                n = unit(reference * .80f + pin_hint * .20f);
        } else {
            const auto &p = out.back();
            if (dot(p.tangent, t) <= .04f)
                return {};
            n = transport_section(p.outward, p.tangent, t);
            if (dot(n, reference) < .12f)
                return {}; // wrong wall or a turn that exceeds this station budget
            const float steer = std::clamp(length(next) / (35.f * mm), .12f, .28f);
            n = unit(n * (1.f - steer) + reference * steer);
        }
        const auto lateral = unit(cross(t, n));
        if (length(lateral) < .9f || (!out.empty() && dot(lateral, out.back().lateral) < .10f))
            return {};
        n = unit(cross(lateral, t));
        const float turn = length(forward - in);
        const float bend_limit = .52f * std::min(length(next), length(prev)) / std::max(turn, .02f);
        Section s{&node, t, lateral, n, 0, 0, 0, 0, false};
        const auto [left, right] = shingle ? shingle_width(ctx, s, candidate) : std::pair{width, width};
        measure_section(ctx, s, plume, std::min(left, bend_limit), std::min(right, bend_limit));
        if (std::min(s.left, s.right) < .24f * mm)
            return {};
        out.push_back(s);
    }
    // Smooth sudden shoulders while respecting every measured width bound.
    const auto limit_growth = [](Section &s, const Section &neighbor) {
        const float growth = .52f * length(s.node->center - neighbor.node->center);
        const float prior = std::min(s.left, s.right);
        s.left = std::min(s.left, neighbor.left + growth);
        s.right = std::min(s.right, neighbor.right + growth);
        s.arch *= std::min(s.left, s.right) / prior;
    };
    for (std::size_t i = 1; i < out.size(); ++i)
        limit_growth(out[i], out[i-1]);
    for (std::size_t i = out.size()-1; i > 0; --i)
        limit_growth(out[i-1], out[i]);
    return out;
}

struct RoofColumn {
    SurfaceHit outer;
    float scalp_depth;
};

std::optional<RoofColumn> scalp_roof(const FitContext &ctx, Vec3f axis, char *reason = nullptr) {
    const auto &a = ctx.a;
    const auto r = a.cranial.skull_radius;
    const auto scalp = ray_cast(a.scalp.mesh, a.scalp.bvh, a.cranial.head_center, axis, 1.85f * r);
    if (reason) *reason = 's';
    if (!scalp) return {};
    if (reason) *reason = 'f';
    if (!card_follicle_footprint(a, scalp->position)) return {};
    if (reason) *reason = 'w';
    // The V048 occupancy cast is inside-out. In a hollow cap it can touch
    // the inner wall first. Read the exterior height from the other end of
    // the same column, skipping any independent stem above the crown.
    const auto inner = scalp->position - axis * (.6f * ctx.mm);
    auto origin = scalp->position + axis * (.55f * r);
    for (unsigned i = 0; i < 8; ++i) {
        const float reach = dot(origin - inner, axis);
        if (reach <= 0.f)
            return {};
        const auto hit = ray_cast(a.mesh, a.exterior_bvh, origin, axis * -1.f, reach);
        if (!hit)
            return {};
        if (dot(hit->normal, axis) > .19f && raised_region(a, ctx.flow, hit->ref.face) < 0) {
            if (reason) *reason = 'a';
            if (aperture_zone(a, hit->position))
                return {};
            if (reason) *reason = '+';
            return RoofColumn{*hit, dot(hit->position - scalp->position, axis)};
        }
        origin = hit->position - axis * (.035f * ctx.mm);
    }
    return {};
}

bool undercoat_column(const FitContext &ctx, Vec3f p, const SurfaceHit &reference, bool lining) {
    const auto &a = ctx.a;
    if (aperture_zone(a, p))
        return false;
    const auto radial = unit(p - a.cranial.head_center);
    if (lining) {
        const auto cover = scalp_roof(ctx, radial);
        return cover && length(cover->outer.position - p) < 12.f * ctx.mm &&
               dot(cover->outer.normal, reference.normal) > .04f;
    }
    const float reach = .63f * a.cranial.skull_radius;
    const auto scalp = ray_cast(a.scalp.mesh, a.scalp.bvh, p + radial * (.4f * ctx.mm), radial * -1.f, reach);
    if (!scalp)
        return false;
    const auto cover = card_follicle_footprint(a, scalp->position);
    return cover && dot(cover->normal, reference.normal) > .4f &&
           a.faces[cover->ref.face].component == a.faces[reference.ref.face].component &&
           length(cover->position - p) < 6.f * ctx.mm;
}

// In the scalp band, a near-side normal match can still project over an
// exposed temple cutout. Check the radial column on the swept card itself.
// Raised structures and long hanging shafts use their local sheet witnesses.
bool supported_scalp_column(const FitContext &ctx, const Candidate &candidate, Vec3f p,
                            const SurfaceHit &reference) {
    if (candidate.undercoat)
        return undercoat_column(ctx, p, reference, candidate.curve == no_route);
    if (candidate.flags & AH_CARD_RANGE_STRUCTURAL)
        return true;
    const auto &a = ctx.a;
    const auto from_head = p - a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    if (dot(from_head, from_head) > 2.89f * r * r || from_head.z < -.42f * r)
        return true;
    const auto axis = unit(from_head);
    const float reach = 8.f * ctx.mm;
    const auto hit = ray_cast(a.mesh, a.exterior_bvh, p + axis * reach, axis * -1.f, 2.f * reach);
    if (!hit || dot(hit->normal, axis) <= .13f || dot(hit->normal, reference.normal) <= .28f)
        return false;
    return a.faces[hit->ref.face].component == a.faces[reference.ref.face].component ||
           (on_upper_dome(a, p) && raised_region(a, ctx.flow, hit->ref.face) < 0 &&
            dot(hit->normal, reference.normal) > .55f && !crosses_part(a, p, hit->position) &&
            !crosses_cavity(a, p, hit->position));
}

struct StripRow {
    std::array<Vec3f, max_columns> position;
    std::array<SurfaceHit, max_columns> support;
    Vec3f outward;
    Vec3f tangent;
    float arc{};
};

struct TileWindow {
    float u0 = 0.f, u1 = 1.f, v0 = 0.f, v1 = 1.f;
};

bool finish_strip(const FitContext &ctx, std::span<const StripRow> strip,
                  const Candidate *candidate, TileWindow window, FittedCard &card) {
    const auto columns = ctx.columns;
    const auto rows = strip.size();
    const auto &frame = ctx.a.frame;
    const float total = strip.back().arc - strip.front().arc;
    const auto tile = tile_rect(ctx.cards, card.tile);
    const auto section_axis = [columns](const StripRow &row) {
        return unit(row.position[columns-1] - row.position[0]);
    };
    std::array<Vec3f, max_columns * max_rows> positions{}, world{};
    std::vector<AhCardVertexV1> vertices(rows * columns);
    for (std::size_t j = 0; j < rows; ++j) {
        const auto &row = strip[j];
        if (j && dot(section_axis(row), section_axis(strip[j-1])) <= .05f)
            return false;
        const float v = std::lerp(window.v0, window.v1, (row.arc - strip.front().arc) / total);
        for (unsigned k = 0; k < columns; ++k) {
            const float u = std::lerp(window.u0, window.u1, float(k) / float(columns - 1));
            const auto i = j * columns + k;
            positions[i] = row.position[k];
            const auto q = frame.world_position(positions[i]);
            world[i] = q;
            auto &out = vertices[i];
            out.position[0] = q.x; out.position[1] = q.y; out.position[2] = q.z;
            out.uv[0] = std::lerp(float(tile.x0) + .5f, float(tile.x1) - .5f, u) / float(ctx.cards.atlas_width);
            out.uv[1] = std::lerp(float(tile.y0) + .5f, float(tile.y1) - .5f, v) / float(ctx.cards.atlas_height);
            const auto color = sample_base_color(ctx.mesh, row.support[k].ref, ctx.solve.fallback_color);
            std::copy(color.begin(), color.end(), out.linear_rgba);
            out.linear_rgba[3] = 1.f;
        }
    }
    std::vector<std::uint32_t> indices;
    indices.reserve((rows - 1) * (columns - 1) * 6);
    std::array<Vec3f, max_columns * max_rows> normals{}, tangents{}, bitangents{};
    std::vector<std::pair<Tri, Aabb>> accepted;
    const unsigned triangles_per_row = 2 * (columns - 1);
    accepted.reserve((rows - 1) * triangles_per_row);
    for (std::uint32_t j = 1; j < rows; ++j) {
        const auto outward = unit(strip[j-1].outward + strip[j].outward);
        for (std::uint32_t k = 1; k < columns; ++k) {
            const auto a = (j-1) * columns + k-1, b = a+1, c = a+columns, d = c+1;
            const auto n0 = unit(cross(positions[b] - positions[a], positions[c] - positions[a]));
            const auto n1 = unit(cross(positions[d] - positions[b], positions[c] - positions[b]));
            if (dot(n0,n1) <= .18f)
                return false;
            for (const auto &ids : {std::array{a,b,c}, std::array{b,d,c}}) {
                const auto [i0,i1,i2] = ids;
                const Tri tri{positions[i0], positions[i1], positions[i2]};
                const auto face = unit(cross(tri[1]-tri[0], tri[2]-tri[0]));
                if (dot(face, outward) < (candidate ? .23f : .08f) || !safe_triangle(ctx, tri))
                    return false;
                const auto &reference = strip[j].support[k - 1];
                const auto supported = [&](Vec3f p) {
                    if (!candidate)
                        return true; // Measured plume rows have their own sheet witnesses.
                    return supported_scalp_column(ctx, *candidate, p, reference);
                };
                if (!supported((tri[0]+tri[1]+tri[2]) * (1.f/3.f)))
                    return false;
                for (unsigned edge = 0; edge < 3; ++edge)
                    if (!supported((tri[edge] + tri[(edge+1)%3]) * .5f))
                        return false;
                const auto box = bounds(tri);
                const float epsilon = .003f * ctx.mm;
                for (unsigned i = 0; i < (j > 2 ? (j - 2) * triangles_per_row : 0u); ++i)
                    if (overlaps(box, accepted[i].second, epsilon) && triangles_touch(tri, accepted[i].first, epsilon))
                        return false;
                accepted.emplace_back(tri, box);
                // Validate the stored float32 world geometry, and fit +U/+V
                // from UV derivatives with the front-face winding as exported.
                const auto e = world[i1]-world[i0], f = world[i2]-world[i0];
                const auto n = unit(cross(e, f));
                if (!std::isfinite(length(e)) || !std::isfinite(length(f)) || dot(n, frame.world_direction(face)) < .99f)
                    return false;
                const auto &v0 = vertices[i0], &v1 = vertices[i1], &v2 = vertices[i2];
                const float du1 = v1.uv[0]-v0.uv[0], dv1 = v1.uv[1]-v0.uv[1];
                const float du2 = v2.uv[0]-v0.uv[0], dv2 = v2.uv[1]-v0.uv[1];
                const float det = du1*dv2 - du2*dv1;
                if (!(det > 0.f))
                    return false;
                const auto t = unit((e * dv2 - f * dv1) * (1.f / det));
                const auto bitangent = unit((f * du1 - e * du2) * (1.f / det));
                for (unsigned k2 = 0; k2 < 3; ++k2) {
                    const auto id = ids[k2];
                    const auto e0 = unit(world[ids[(k2+1)%3]] - world[id]);
                    const auto e1 = unit(world[ids[(k2+2)%3]] - world[id]);
                    const float angle = std::atan2(length(cross(e0,e1)), dot(e0,e1));
                    normals[id] = normals[id] + n * angle;
                    tangents[id] = tangents[id] + t * angle;
                    bitangents[id] = bitangents[id] + bitangent * angle;
                }
                indices.insert(indices.end(), ids.begin(), ids.end());
            }
        }
    }
    for (std::size_t i = 0; i < vertices.size(); ++i) {
        auto &v = vertices[i];
        const auto geom = unit(normals[i]);
        const auto source = frame.world_direction(strip[i/columns].support[i%columns].normal);
        const auto n = unit(geom * .88f + source * .12f);
        const auto t = unit(project(tangents[i], n));
        const float handedness = dot(cross(n, t), unit(bitangents[i]));
        if (!(std::abs(handedness) > .35f))
            return false;
        if (i >= columns) {
            const auto &previous = vertices[i - columns];
            if (dot(t, {previous.tangent[0], previous.tangent[1], previous.tangent[2]}) < .05f ||
                dot(n, {previous.normal[0], previous.normal[1], previous.normal[2]}) < .05f ||
                (handedness < 0.f) != (previous.tangent[3] < 0.f))
                return false;
        }
        v.normal[0] = n.x; v.normal[1] = n.y; v.normal[2] = n.z;
        v.tangent[0] = t.x; v.tangent[1] = t.y; v.tangent[2] = t.z;
        v.tangent[3] = handedness < 0.f ? -1.f : 1.f;
    }
    // Check the smoothed vertex frame against every incident face as well as
    // its neighbors, including winding and the reconstructed +V direction.
    for (std::size_t j = 0; j < indices.size(); j += 3) {
        const auto ia = indices[j], ib = indices[j+1], ic = indices[j+2];
        const auto e = world[ib] - world[ia], f = world[ic] - world[ia];
        const auto n = unit(cross(e, f));
        const float du1 = vertices[ib].uv[0] - vertices[ia].uv[0];
        const float du2 = vertices[ic].uv[0] - vertices[ia].uv[0];
        const auto along = unit(f * du1 - e * du2);
        for (const auto id : {ia, ib, ic}) {
            const auto &v = vertices[id];
            const Vec3f geom{v.normal[0], v.normal[1], v.normal[2]};
            const Vec3f tangent{v.tangent[0], v.tangent[1], v.tangent[2]};
            if (dot(geom, n) <= 0.f || dot(cross(geom, tangent), along) * v.tangent[3] <= 0.f)
                return false;
        }
    }
    card.vertices = std::move(vertices);
    card.indices = std::move(indices);
    card.root = (strip.front().position[0] + strip.front().position[columns-1]) * .5f;
    card.mid = (strip[rows/2].position[0] + strip[rows/2].position[columns-1]) * .5f;
    for (const auto &row : strip)
        for (unsigned k = 0; k < columns; ++k) {
            card.coverage_samples.push_back(row.support[k].position);
            card.coverage_samples.push_back(row.position[k]);
        }
    return true;
}

bool build_strip(const FitContext &ctx, const Candidate &candidate, std::span<const Section> sections,
                 float width_scale, FittedCard &card) {
    const auto columns = ctx.columns;
    const float total = sections.back().node->arc - sections.front().node->arc;
    const bool shingle = candidate.layer < AH_CARD_LAYER_BREAKUP && !(candidate.flags & AH_CARD_RANGE_STRUCTURAL);
    const auto &curve = candidate.curve != no_route ? ctx.draft.curves[candidate.curve] : DraftCurve{};
    // v5 keeps canopy and fringe cards as overlapping curtains. Strong taper is
    // reserved for long trailing, braided, or breakup courses where it reads as
    // a real terminal silhouette instead of a sawtooth gap.
    const bool long_trailing = candidate.layer == AH_CARD_LAYER_BREAKUP ||
        (candidate.curve != no_route && (curve.braid_bundle >= 0 || curve.kind == CurveKind::crown_bridge ||
                                         curve.updo_region == MTG_UPDO_COIL));
    const float tip_taper = long_trailing ? .54f : .18f;
    const float taper_start = long_trailing ? .80f : .84f;
    std::array<StripRow, max_rows> strip{};
    for (std::size_t j = 0; j < sections.size(); ++j) {
        const auto &s = sections[j];
        auto &row = strip[j];
        row.outward = s.outward;
        row.tangent = s.tangent;
        row.arc = s.node->arc;
        const float v = (row.arc - sections.front().node->arc) / total;
        const float root_width = shingle ? (candidate.layer == AH_CARD_LAYER_BASE ? .94f : .80f) : .54f;
        const float taper = std::lerp(root_width, 1.f, ramp(v / .18f)) *
                            (1.f - tip_taper * ramp((v - taper_start) / (1.f - taper_start)));
        bool accepted = false;
        // Trim a constrained shoulder at this station instead of narrowing the whole course.
        for (const float shoulder : {1.f, .82f, .64f, .46f}) {
            const float scale = taper * width_scale * shoulder;
            accepted = true;
            for (unsigned k = 0; k < columns; ++k) {
                const float x = 2.f * float(k) / float(columns - 1) - 1.f;
                const float bend = columns == 4 ? x*x : columns == 3 ? std::abs(x) : 0.f;
                const float side = (x < 0.f ? s.left : s.right) * x * scale;
                const auto projected = (shingle || k == 0 || k + 1 == columns) && std::abs(side) > .1f * ctx.mm ?
                    lateral_witness(ctx, s, side) : std::optional<SurfaceHit>{};
                float depth = -bend * s.arch * scale;
                if (shingle && projected && columns != 2) {
                    const float measured = dot(projected->position - s.node->hit.position, s.outward);
                    depth = std::lerp(depth, std::clamp(measured, -1.55f * s.arch * scale, .32f * s.arch * scale), .54f);
                }
                const float shear_scale = long_trailing ? 1.f : .28f;
                const float length_shear = shear_scale * (.043f + .024f * float((candidate.random_key + j * 3 + k * 7) % 9) / 8.f) *
                    std::abs(x) * ramp((v - .64f) / .36f);
                const auto p = s.node->center + s.lateral * side + s.outward * depth +
                    s.tangent * (length_shear * total * (x < 0.f ? -1.f : 1.f));
                if (solid_gap(ctx.a, p) < ctx.clearance || crosses_part(ctx.a, s.node->hit.position, p) ||
                    !supported_scalp_column(ctx, candidate, p, s.node->hit)) {
                    accepted = false;
                    break;
                }
                row.position[k] = p;
                row.support[k] = projected.value_or(s.node->hit);
            }
            if (accepted || !shingle)
                break;
        }
        if (!accepted)
            return false;
    }
    const TileWindow window = candidate.layer == AH_CARD_LAYER_BASE && shingle ? TileWindow{.06f, .94f, .085f, 1.f} :
        shingle ? TileWindow{.03f, .97f, .035f, 1.f} : TileWindow{};
    return finish_strip(ctx, std::span(strip).first(sections.size()), &candidate, window, card);
}


std::optional<FittedCard> fit(const FitContext &ctx, const Candidate &candidate, unsigned triangle_limit) {
    const unsigned row_limit = std::min(max_rows, 1 + triangle_limit / (2 * (ctx.columns - 1)));
    if (row_limit < 4)
        return {};
    auto nodes = supported_shaft(ctx, candidate);
    if (nodes.size() < 4 || nodes.back().arc < (candidate.undercoat ? 4.f : 9.f) * ctx.mm)
        return {};
    const auto &curve = ctx.draft.curves[candidate.curve];
    const auto shaft = visible(ctx.draft, curve);
    const auto original_size = nodes.size();
    extend_emergence(ctx, candidate, nodes);
    const auto extension = nodes.size() - original_size;
    const float spacing = std::lerp(9.5f, 5.6f, float(ctx.cards.triangle_budget - 5000) / 30000.f) * ctx.mm;
    // Stagger the authored emerging stations and terminal wisps in addition
    // to their source lengths. Only use positions within the supported span.
    std::size_t first = 0, last = nodes.size();
    if (nodes.size() > 12 && !candidate.undercoat) {
        first += candidate.layer > 0 && random(candidate.random_key + 2) < .65f;
        last -= candidate.layer == 2 && random(candidate.random_key + 3) < .64f;
    }
    FittedCard card;
    for (unsigned attempt = 0; attempt < 3 && last - first >= 4; ++attempt) {
        const std::vector<Node> sub(nodes.begin() + first, nodes.begin() + last);
        const auto rows = select_stations(sub, spacing, row_limit, ctx.mm);
        const auto sections = rows.empty() ? std::vector<Section>{} : make_sections(ctx, candidate, sub, rows);
        if (!sections.empty()) {
            const auto &middle = sections[sections.size()/2];
            for (float scale : {1.f, .76f, .50f}) {
                card.tile = 2 * candidate.layer + unsigned(candidate.undercoat ||
                    scale * (middle.left + middle.right) < (candidate.layer == 2 ? 4.f : 9.f) * ctx.mm);
                if (!build_strip(ctx, candidate, sections, scale, card))
                    continue;
                card.flags = candidate.flags;
                if (nodes.size() + 1 < shaft.size() || first || last != nodes.size())
                    card.flags |= AH_CARD_RANGE_SUPPORT_TRIMMED;
                if (std::ranges::any_of(sections, [](const Section &s) { return s.plume; }))
                    card.flags |= AH_CARD_RANGE_PLUME_SECTION;
                if (std::ranges::any_of(sections, [&](const Section &s) { return s.thickness <= .25f * ctx.mm; }))
                    card.flags |= AH_CARD_RANGE_DEPTH_UNOBSERVED;
                return card;
            }
        }
        // Retry without the extension before discarding any authored shaft.
        first = first < extension ? extension : first + std::max<std::size_t>(1, (last - first) / 9);
        if (attempt == 1)
            last -= std::max<std::size_t>(1, (last - first) / 10);
    }
    return {};
}

struct FittedCourse {
    FittedCard card;
    std::uint32_t guide;
    float priority;
};

Vec3f row_center(const StripRow &row, unsigned columns) {
    return (row.position[0] + row.position[columns-1]) * .5f;
}

// Turn each contiguous, witnessed run into separate overlapping courses. If
// a sweep fails, subdivide it instead of creating a bridge over missing rows.
void fit_course_runs(const FitContext &ctx, std::span<const std::optional<StripRow>> rows,
                     const Candidate *lining, TileWindow window, unsigned tile, unsigned flags,
                     std::uint32_t guide, float priority, std::vector<FittedCourse> &out) {
    std::size_t first = 0;
    while (first + 1 < rows.size()) {
        if (!rows[first] || !rows[first+1]) {
            ++first;
            continue;
        }
        std::array<StripRow, max_rows> run{};
        unsigned count = 1;
        run[0] = *rows[first];
        run[0].arc = 0.f;
        while (count < run.size() && first + count < rows.size() && rows[first + count]) {
            auto next = *rows[first + count];
            const float step = length(row_center(next, ctx.columns) - row_center(run[count-1], ctx.columns));
            if (step < .16f * ctx.mm || step > 23.f * ctx.mm || dot(next.outward, run[count-1].outward) < .30f)
                break;
            next.arc = run[count-1].arc + step;
            run[count++] = next;
        }
        FittedCard card;
        card.tile = tile;
        card.flags = flags;
        while (count >= 2) {
            if (finish_strip(ctx, std::span(run).first(count), lining, window, card)) {
                out.push_back({std::move(card), guide, priority - .03f * float(first)});
                break;
            }
            --count;
        }
        first += count >= 2 ? count - 1 : 1;
    }
}

std::uint32_t nearest_guide_pin(const FitContext &ctx, Vec3f p) {
    std::uint32_t best = 0;
    float best_distance = std::numeric_limits<float>::infinity();
    for (std::uint32_t i = 0; i < ctx.draft.guide_curve_count; ++i) {
        const auto &curve = ctx.draft.curves[i];
        if (curve.pin.triangle < 0 || curve.stem_routed)
            continue;
        const auto delta = p - scalp_pin_position(ctx.a.scalp, curve.pin);
        const float distance = dot(delta, delta);
        if (distance < best_distance) {
            best_distance = distance;
            best = i;
        }
    }
    return best;
}

struct LiningTile {
    float u0, u1, v0, v1;
};

Vec3f scalp_axis(const SourceAnalysis &a, int bank, float u, float v) {
    const float lon = u * degrees;
    const auto center = a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    const float y = a.parting.split() ? a.parting.at(center.x + 1.08f * r * std::sin(lon)).y : center.y;
    const float offset = std::asin(std::clamp((y - center.y) / r, -.48f, .48f));
    const float phi = std::clamp(v * degrees * float(bank) + offset, -1.52f, 1.52f);
    return {std::sin(lon) * std::cos(phi), std::sin(phi), std::cos(lon) * std::cos(phi)};
}

// Two banks of overlapping, recessed courses. Subdivide against the measured
// footprint until the entire patch (including its swept triangles) is safe.
// Wider patches belong to the continuous roof, smaller ones to clipped edges.
void fit_lining_tile(const FitContext &ctx, const Candidate &lining, LiningTile tile,
                     int bank, unsigned course, unsigned splits, std::vector<FittedCourse> &out) {
    const auto &a = ctx.a;
    const float mid_u = .5f * (tile.u0 + tile.u1), mid_v = .5f * (tile.v0 + tile.v1);
    const auto mid_axis = scalp_axis(a, bank, mid_u, mid_v);
    const auto middle = scalp_roof(ctx, mid_axis);
    const unsigned count = std::clamp(1u + unsigned(std::ceil((tile.v1 - tile.v0) / 6.8f)), 3u, 7u);
    std::array<StripRow, max_rows> rows{};
    bool complete = bool(middle);
    for (unsigned j = 0; j < count && complete; ++j) {
        const float v = std::lerp(tile.v0, tile.v1, float(j) / float(count-1));
        auto &row = rows[j];
        for (unsigned k = 0; k < ctx.columns; ++k) {
            const float width_u = float(bank > 0 ? k : ctx.columns-1-k) / float(ctx.columns-1);
            const float u = std::lerp(tile.u0, tile.u1, width_u);
            const auto axis = scalp_axis(a, bank, u + 2.1f * std::sin((v + 27.f) * degrees * 1.3f), v);
            const auto roof = scalp_roof(ctx, axis);
            if (!roof) {
                complete = false;
                break;
            }
            const float thick = roof->scalp_depth;
            const float recess = std::clamp((.26f + .038f * float(course % 3)) * thick, .70f * ctx.mm, 5.f * ctx.mm);
            auto p = roof->outer.position - axis * recess;
            if (solid_gap(a, p) < ctx.clearance || crosses_cavity(a, p, roof->outer.position))
                p = roof->outer.position + axis * (.46f * ctx.mm);
            if (solid_gap(a, p) < ctx.clearance || aperture_zone(a, p)) {
                complete = false;
                break;
            }
            row.position[k] = p;
            row.support[k] = roof->outer;
            row.outward = row.outward + axis;
        }
        if (complete) {
            row.outward = unit(row.outward);
            if (j)
                row.arc = rows[j-1].arc + length(row_center(row, ctx.columns) - row_center(rows[j-1], ctx.columns));
        }
    }
    if (complete && rows[count-1].arc > 1.f * ctx.mm) {
        FittedCard card;
        card.tile = course % 5 == 0 ? 1u : 0u;
        card.flags = AH_CARD_RANGE_UNDERCOAT;
        if (finish_strip(ctx, std::span(rows).first(count), &lining, {.15f, .85f, .19f, .67f}, card)) {
            const auto guide = nearest_guide_pin(ctx, card.root);
            const float priority = 2.5f - std::abs(mid_u + 10.f) / 155.f - std::max(mid_v, 0.f) / 190.f;
            out.push_back({std::move(card), guide, priority});
            return;
        }
    }
    if (!splits)
        return;
    // Trim narrow cutouts without collapsing the neighboring valid course.
    const float width = (tile.u1 - tile.u0) * std::cos(std::min(mid_v, 81.f) * degrees);
    if (1.16f * width > tile.v1 - tile.v0) {
        const float overlap = .035f * (tile.u1 - tile.u0);
        fit_lining_tile(ctx, lining, {tile.u0, mid_u + overlap, tile.v0, tile.v1}, bank, course, splits-1, out);
        fit_lining_tile(ctx, lining, {mid_u - overlap, tile.u1, tile.v0, tile.v1}, bank, course, splits-1, out);
    } else {
        const float overlap = .035f * (tile.v1 - tile.v0);
        fit_lining_tile(ctx, lining, {tile.u0, tile.u1, tile.v0, mid_v + overlap}, bank, course, splits-1, out);
        fit_lining_tile(ctx, lining, {tile.u0, tile.u1, mid_v - overlap, tile.v1}, bank, course, splits-1, out);
    }
}

std::vector<FittedCourse> fit_scalp_lining(const FitContext &ctx) {
    std::vector<FittedCourse> out;
    if (!(ctx.cards.flags & AH_CARD_INCLUDE_UNDERCOAT_CAP) || !ctx.a.strips.empty())
        return out;
    const float lod = float(ctx.cards.triangle_budget - 5000) / 30000.f;
    const float pitch = std::lerp(21.f, 16.f, lod);
    // Staggered banks overlap by roughly 70% along the crown seam. The
    // overlap keeps the parting continuous while the recessed fit still trims
    // unsupported or inward-facing patches.
    const float bank_step = .40f * pitch;
    if (std::getenv("AH_CARDS_DEBUG")) {
        const auto &a = ctx.a;
        auto z = a.cranial.head_center.z;
        std::fprintf(stderr, "DOME r=%.1f crown=%.2f brow=%.2f forehead=%.2f split=%u\n", a.cranial.skull_radius/ctx.mm,
                     (a.cranial.crown_center.z-z)/a.cranial.skull_radius, (a.cavity.brow_hem_z-z)/a.cranial.skull_radius,
                     (a.cavity.forehead_x-a.cranial.head_center.x)/a.cranial.skull_radius,unsigned(a.parting.split()));
        for (float u=-100.f;u<=96.f;u+=7.f) {
            std::fprintf(stderr,"%+4.0f ",u);
            for (float v=-84.f;v<=84.f;v+=4.f) {
                char code = '?';
                const auto axis=scalp_axis(a,v<0?-1:1,u,std::abs(v));
                const auto ray=scalp_roof(ctx,axis,&code);
                if (ray && solid_gap(a,ray->outer.position) < ctx.clearance) code = 'h';
                std::fputc(code,stderr);
            }
            std::fputc('\n',stderr);
        }
    }
    const Candidate lining{no_route, no_route, 0u, AH_CARD_LAYER_LINING, 0u, AH_CARD_RANGE_UNDERCOAT, true};
    for (int bank : {-1, 1}) {
        unsigned course = 0;
        const float stagger = bank > 0 ? .5f * bank_step : 0.f;
        for (float u = -106.f + stagger; u <= 91.f; u += bank_step, ++course) {
            for (float v = -3.5f; v < 80.f; v += 22.f) {
                const float v1 = std::min(84.f, v + 28.f);
                fit_lining_tile(ctx, lining, {u - .65f * pitch, u + .65f * pitch, v, v1}, bank, course, 3, out);
            }
        }
    }
    return out;
}

struct MeasuredCourse {
    std::uint32_t guide;
    std::span<const CardSectionWitness> stations;
    float score;
};

// Select a long, well-measured route per raised region. Fibers from the same
// route describe one volume, so the result is independent of fiber density.
std::map<std::int32_t, MeasuredCourse> plume_courses(const FitContext &ctx) {
    std::map<std::int32_t, MeasuredCourse> regions;
    std::vector<bool> seen(ctx.witnesses.size());
    for (const auto &curve : ctx.draft.curves) {
        const auto route = curve.scalp_route;
        if (!curve.stem_routed || curve.guide_curve_index < 0 || route >= seen.size() || seen[route])
            continue;
        seen[route] = true;
        const auto &stations = ctx.witnesses[route];
        if (stations.size() < 5 || stations.front().region < 0)
            continue;
        float length_scale = 0.f, width = 0.f, depth = 0.f;
        for (std::size_t i = 1; i < stations.size(); ++i) {
            const auto &w = stations[i];
            if (w.right - w.left < 2.f * ctx.mm || w.thickness < 1.1f * ctx.mm)
                continue;
            length_scale += length(w.sample.position - stations[i-1].sample.position);
            width = std::max(width, w.right - w.left);
            depth = std::max(depth, w.thickness);
        }
        if (length_scale < 26.f * ctx.mm || std::min(width, depth) < 6.f * ctx.mm ||
            std::max(width, depth) < 13.f * ctx.mm)
            continue;
        const float score = length_scale * std::sqrt(width * depth);
        const auto region = stations.front().region;
        if (auto it = regions.find(region); it == regions.end() || score > it->second.score)
            regions.insert_or_assign(region, MeasuredCourse{std::uint32_t(curve.guide_curve_index), stations, score});
    }
    return regions;
}

std::optional<StripRow> plume_row(const FitContext &ctx, const CardSectionWitness &section,
                                 float angle, float half_angle) {
    const auto &a = ctx.a;
    const auto cross_axis = unit(cross(section.tangent, section.axis));
    const float width = section.right - section.left;
    if (width < 1.4f * ctx.mm || section.thickness < .7f * ctx.mm || length(cross_axis) < .9f ||
        section.sample.support.face < 0)
        return {};
    StripRow row{};
    unsigned observed = 0;
    const auto &plane_ref = section.sample.support;
    const SurfaceHit section_ref{plane_ref, section.sample.position, section.sample.outward, 0.f};
    for (unsigned k = 0; k < ctx.columns; ++k) {
        const float u = 2.f * float(k) / float(ctx.columns-1) - 1.f;
        const float theta = angle + half_angle * u;
        const float across = std::cos(theta), depth_u = std::sin(theta);
        const float width_u = .5f + .492f * across;
        const float station = width_u * float(plume_depth_slices-1);
        const auto i = std::size_t(station);
        const float t = station - float(i);
        const auto low = std::lerp(section.depth[i].x, section.depth[i+1].x, t);
        const auto high = std::lerp(section.depth[i].y, section.depth[i+1].y, t);
        const float depth = std::lerp(.5f * (low + high), depth_u > 0.f ? high : low, ramp(std::abs(depth_u)/.34f));
        const auto radial = unit(section.axis * across + cross_axis * (depth_u * std::clamp(width / section.thickness, .45f, 2.2f)));
        const auto target = section.sample.position + section.axis * std::lerp(section.left, section.right, width_u) + cross_axis * depth;
        const float reach = std::clamp(.40f * std::min(width, section.thickness), 3.2f * ctx.mm, 9.f * ctx.mm);
        const auto support = nearest_exterior(a, target, reach, {radial, .06f, invalid_id, invalid_id, {}});
        const bool compatible = support && raised_region(a, ctx.flow, support->ref.face) == section.region;
        const float correction = compatible ? std::clamp(dot(support->position - target, radial),
                                                       -2.1f * ctx.mm, 4.2f * ctx.mm) : 0.f;
        // The slice already measures the outer envelope. Use the local BVH
        // hit to adjust it gently and sample tint without imprinting every
        // individual ridge or notch on this recessed scaffold.
        auto p = target + radial * (correction * .30f - (.63f + .30f * u * u) * ctx.mm);
        if (solid_gap(a, p) < ctx.clearance)
            return {};
        if (compatible && crosses_cavity(a, p, support->position)) {
            p = support->position + support->normal * (.32f * ctx.mm);
            if (solid_gap(a, p) < ctx.clearance)
                return {};
        }
        observed += compatible;
        row.position[k] = p;
        row.support[k] = compatible ? *support : section_ref;
        row.outward = row.outward + radial;
    }
    if (observed == 0)
        return {};
    row.outward = unit(row.outward);
    return row;
}

std::vector<FittedCourse> fit_plume_wrapping(const FitContext &ctx) {
    std::vector<FittedCourse> out;
    const float lod = float(ctx.cards.triangle_budget - 5000) / 30000.f;
    const float spacing = std::lerp(7.9f, 4.8f, lod) * ctx.mm;
    const unsigned sectors = ctx.cards.triangle_budget < 9000 ? 5u : 7u;
    const float step = 2.f * std::numbers::pi_v<float> / float(sectors);
    for (const auto &[region, course] : plume_courses(ctx)) {
        if (std::getenv("AH_CARDS_DEBUG")) {
            auto z=[](const auto &w) {return w.sample.position.z;};
            auto [lo,hi]=std::minmax_element(course.stations.begin(),course.stations.end(),[&](const auto&a,const auto&b){return z(a)<z(b);});
            std::fprintf(stderr,"PLUME region=%d guide=%u raw_stations=%zu z=%.2f .. %.2f groom mm below core\n",
                region,course.guide,course.stations.size(),(ctx.a.cranial.head_center.z-z(*hi))/ctx.mm,(ctx.a.cranial.head_center.z-z(*lo))/ctx.mm);
        }
        for (unsigned sector = 0; sector < sectors; ++sector) {
            std::vector<std::optional<StripRow>> rows;
            float arc = spacing;
            for (std::size_t i = 0; i < course.stations.size(); ++i) {
                const auto &w = course.stations[i];
                if (i)
                    arc += length(w.sample.position - course.stations[i-1].sample.position);
                if (arc < spacing && i + 1 < course.stations.size())
                    continue;
                arc = 0.f;
                const float center = (float(sector) + .17f) * step;
                auto row = plume_row(ctx, w, center, .64f * step);
                if (!row)
                    row = plume_row(ctx, w, center, .48f * step);
                rows.push_back(row);
            }
            const auto before = out.size();
            fit_course_runs(ctx, rows, nullptr, {.10f, .90f, .14f, .76f}, sector % 2,
                            AH_CARD_RANGE_STRUCTURAL | AH_CARD_RANGE_PLUME_SECTION,
                            course.guide, 1.f - .01f * float(sector), out);
            if (std::getenv("AH_CARDS_DEBUG")) {
                std::fprintf(stderr," %u ", sector);
                for (const auto &row: rows) std::fputc(row?'+':'.', stderr);
                std::fprintf(stderr," -> %zu cards / %zu tris\n",out.size()-before,
                    std::accumulate(out.begin()+before,out.end(),std::size_t{},[](auto n,const auto &c){return n+c.card.indices.size()/3;}));
            }
        }
    }
    return out;
}

using RouteCell = std::tuple<SpatialCell, SpatialCell, ComponentId>;

// Multi-station course occupancy. Weight shared coverage as well as same-layer
// coverage so a small budget spreads over the scan before duplicating a lock.
// Heap entries are upper bounds because coverage weights can only decrease.
class Coverage {
public:
    explicit Coverage(float cell_size) : size(cell_size) {}

    std::uint32_t intern(Vec3f p) {
        const auto [i, inserted] = cells.try_emplace(spatial_cell(p, size), std::uint32_t(hits.size()));
        if (inserted)
            hits.emplace_back();
        return i->second;
    }

    void visit(std::span<const Vec3f> samples, unsigned layer) {
        std::vector<std::uint32_t> seen;
        seen.reserve(samples.size());
        for (const auto p : samples)
            seen.push_back(intern(p));
        std::sort(seen.begin(), seen.end());
        seen.erase(std::unique(seen.begin(), seen.end()), seen.end());
        for (const auto id : seen) {
            ++hits[id][layer];
            ++hits[id][layer_count];
        }
    }

    float score(const Candidate &c) const {
        float novelty = 0.f;
        for (unsigned i = 0; i < c.coverage_count; ++i) {
            const auto &h = hits[c.coverage[i]];
            novelty += 1.f / (1.f + .62f * h[layer_count] + 1.7f * h[c.layer]);
        }
        const float priority = 1.f + .053f * c.priority;
        return priority * novelty / std::sqrt(float(c.coverage_count + 2));
    }

private:
    float size;
    std::map<SpatialCell, std::uint32_t> cells;
    std::vector<std::array<std::uint32_t, layer_count + 1>> hits;
};

using CandidateList = std::array<std::vector<Candidate>, layer_count>;
CandidateList cluster(const FitContext &ctx, Coverage &coverage) {
    CandidateList candidates;
    for (std::uint32_t i = ctx.draft.guide_curve_count; i < ctx.draft.curves.size(); ++i) {
        const auto &c = ctx.draft.curves[i];
        const auto shaft = visible(ctx.draft, c);
        if (shaft.size() < 4 || c.guide_curve_index < 0 || unsigned(c.guide_curve_index) >= ctx.draft.guide_curve_count)
            continue;
        const bool undercoat = c.kind == CurveKind::conformal_undercoat || c.kind == CurveKind::posterior_undercoat;
        if (undercoat && (!(ctx.cards.flags & AH_CARD_INCLUDE_UNDERCOAT_CAP) || c.pin.triangle < 0 ||
            !card_follicle_footprint(ctx.a, scalp_pin_position(ctx.a.scalp, c.pin))))
            continue;
        const auto type = c.feature >= 0 ? ctx.flow.features[c.feature].kind : FeatureKind::sheet;
        const bool fringe = c.foreground_tier == MTG_TIER_FRINGE || type == FeatureKind::bang;
        const bool cheek = c.foreground_tier == MTG_TIER_CHEEK || type == FeatureKind::cheek_petal;
        const bool structural = c.stem_routed || c.braid_bundle >= 0 || c.updo_region == MTG_UPDO_COIL;
        const bool wisp = type == FeatureKind::thin_wisp || type == FeatureKind::ahoge;
        const unsigned layer = undercoat || c.layer == MTG_LAYER_UNDERCOAT ? AH_CARD_LAYER_BASE :
            c.layer == MTG_LAYER_HALO || wisp ? AH_CARD_LAYER_BREAKUP : AH_CARD_LAYER_BODY;
        const float bank = crown_bank(ctx.a, shaft[shaft.size()/8].sample.position);
        const bool part_bank = bank != 0.f && std::abs(bank) < 8.f * ctx.mm;
        const unsigned priority = 3u*fringe + 2u*cheek + 2u*structural + 2u*wisp + 2u*part_bank + undercoat;
        const unsigned flags = (undercoat ? AH_CARD_RANGE_UNDERCOAT : 0u) | (fringe ? AH_CARD_RANGE_FRINGE : 0u) |
            (cheek ? AH_CARD_RANGE_CHEEK : 0u) | (structural ? AH_CARD_RANGE_STRUCTURAL : 0u);
        // Strip fibers share a feature per authored strip, not a volume scalp route.
        const auto route = !ctx.a.strips.empty() ? std::uint32_t(c.feature) :
            c.kind == CurveKind::crown_bridge || c.kind == CurveKind::conformal_undercoat ? no_route : c.scalp_route;
        Candidate candidate{i, route, hash(ctx.cards.seed ^ i), layer, priority, flags, undercoat};
        const auto last = candidate.coverage.size() - 1;
        for (std::size_t j = 0; j <= last; ++j) {
            const auto id = coverage.intern(shaft[j * (shaft.size()-1)/last].sample.position);
            auto end = candidate.coverage.begin() + candidate.coverage_count;
            if (std::find(candidate.coverage.begin(), end, id) == end)
                candidate.coverage[candidate.coverage_count++] = id;
        }
        candidates[layer].push_back(candidate);
    }
    return candidates;
}

struct RankedCandidate {
    float score;
    std::uint32_t seed;
    std::size_t index;
    bool operator<(const RankedCandidate &other) const noexcept {
        return std::tie(score, seed, index) < std::tie(other.score, other.seed, other.index);
    }
};

// Analytical cutout atlas. Subsamples store coverage separately from the
// foremost strand's shading and attributes. A tile owns its padding and is
// independent of all other tiles, including during dilation.
struct Strand {
    float offset, target, width, root, tip, amplitude, phase, wave, micro, shade, depth;
    std::uint8_t id;
};
struct Subsample {
    float alpha{}, cover{}, shade{}, depth{}, ao{};
    Vec3f normal{};
    std::uint8_t id{};
};
std::uint8_t byte(float x) { return static_cast<std::uint8_t>(std::lround(std::clamp(x, 0.f, 1.f) * 255.f)); }
float srgb(float x) { return x <= .0031308f ? 12.92f*x : 1.055f*std::pow(x, 1.f/2.4f)-.055f; }

std::vector<Strand> make_strands(unsigned tile, std::uint32_t seed) {
    // v5 keeps every tile strand-authored. There is no rectangular backing
    // layer, so the count and width are balanced to leave deliberate airy gaps.
    constexpr std::array counts{500u, 520u, 440u, 480u, 340u, 300u};
    constexpr std::array clumps{12u, 10u, 8u, 7u, 5u, 3u};
    const auto count = counts[tile];
    const bool inner = tile < 2;
    const bool hero = tile == 2 || tile == 3;
    const bool flyaway_tile = tile == 5;
    std::vector<Strand> strands;
    strands.reserve(count);
    for (unsigned i = 0; i < count; ++i) {
        const auto key = hash(seed ^ ((tile + 1) * 0x9e3779b9u) ^ i);
        const auto r = [=](unsigned k) { return random(key + k * 0xc2b2ae35u); };
        const float u = (float(i) + .12f + .75f * r(0)) / float(count);
        const float middle = (std::floor(u * clumps[tile]) + .5f) / float(clumps[tile]);
        const float center = std::lerp(u, middle, .18f + .45f * r(1));
        const float edge = std::abs(center - .5f) * 2.f;
        const bool flyaway = flyaway_tile || (tile == 4 && r(10) < .23f);
        const float target = .5f + (center - .5f) * (flyaway ? .96f : .74f - .052f * float(tile));

        float root = .02f + .22f * r(3);
        if (flyaway_tile)
            root = std::lerp(-.02f, .03f, r(3));
        else if (hero)
            root = -.01f + .055f * r(3) + .045f * std::pow(edge, 1.7f);
        else if (inner)
            root = -.01f + .045f * r(3) + .045f * std::pow(edge, 1.7f);

        float tip = .62f + .38f * r(4) - .10f * edge;
        if (flyaway_tile)
            tip = .86f + .15f * r(4) - .06f * std::pow(edge, 1.8f);
        else if (hero)
            tip = .86f + .155f * r(4) - .065f * std::pow(edge, 1.8f) - .11f * r(4) * r(4);
        tip = std::clamp(tip, flyaway_tile || hero ? .66f : .48f, 1.f);
        if (tip <= root + .28f)
            tip = std::min(1.f, root + .32f);

        const float base_width = hero || inner ? .0018f + .0024f * r(2) : .0010f + .0015f * r(2);
        const float width = base_width * (inner ? 1.f : hero ? .90f : tile == 4 ? .86f : .74f);
        const float du = (hero ? -.036f : -.072f) + (hero ? .072f : .144f) * r(7);
        const float bend = (hero ? .006f : .010f) + (hero ? .011f : .016f) * r(8);
        const float micro = .0012f + .0022f * r(11);
        const float gather = flyaway_tile ? .02f : hero ? (tile == 2 ? .06f : .04f) : .06f;
        const float shade = (inner ? .74f : hero ? .70f : .66f) + .28f * r(8);
        strands.push_back({u, target, width, root, tip, bend * (flyaway ? 2.35f : 1.f),
            2.f * std::numbers::pi_v<float> * r(6),
            2.f * std::numbers::pi_v<float> * (.33f + .8f * r(7)), micro, shade, .22f + .78f * r(9),
            static_cast<std::uint8_t>(1 + hash(key ^ 0x95a713d9u) % 255)});
        strands.back().target = std::lerp(target, .5f + (center - .5f) * (flyaway ? .96f : .74f - .052f * float(tile)),
                                           .12f * gather);
    }
    std::stable_sort(strands.begin(), strands.end(), [](const Strand &a, const Strand &b) { return a.depth < b.depth; });
    return strands;
}

void dilate_tile(CardStorage &out, const CardSolveOptions &o, unsigned tile, const Tile &active) {
    const unsigned start = tile * o.atlas_width / AH_CARD_TILE_COUNT_V1;
    const unsigned end = (tile + 1) * o.atlas_width / AH_CARD_TILE_COUNT_V1;
    const unsigned width = end - start, height = o.atlas_height;
    constexpr auto unassigned = std::numeric_limits<std::uint32_t>::max();
    std::vector<std::uint32_t> source(std::size_t(width) * height, unassigned), queue;
    queue.reserve(source.size());
    const auto at = [&](unsigned local) { return 4 * (std::size_t(local / width) * o.atlas_width + start + local % width); };
    for (unsigned i = 0; i < source.size(); ++i) {
        if (out.pixels[0][at(i)+3] >= 12) {
            source[i] = i;
            queue.push_back(i);
        }
    }
    if (queue.empty())
        throw SolveError(MTG_INTERNAL_ERROR, "Procedural cards tile rasterized no strands");
    for (std::size_t j = 0; j < queue.size(); ++j) {
        const auto i = queue[j];
        const auto add = [&](unsigned p) {
            if (source[p] == unassigned) {
                source[p] = source[i];
                queue.push_back(p);
            }
        };
        if (i % width) add(i-1);
        if (i % width + 1 < width) add(i+1);
        if (i >= width) add(i-width);
        if (i + width < source.size()) add(i+width);
    }
    for (unsigned i = 0; i < source.size(); ++i) {
        const auto p = at(i), donor = at(source[i]);
        if (out.pixels[0][p+3] < 12) {
            std::copy_n(out.pixels[0].data() + donor, 3, out.pixels[0].data() + p);
            std::copy_n(out.pixels[1].data() + donor, 3, out.pixels[1].data() + p);
            out.pixels[2][p] = out.pixels[2][donor];
            out.pixels[2][p+2] = out.pixels[2][donor+2];
            out.pixels[2][p+3] = out.pixels[2][donor+3];
        }
        out.pixels[1][p+3] = 255;
        const float v = (float(i / width) - float(active.y0)) / float(active.y1 - active.y0 - 1);
        out.pixels[2][p+1] = byte(v);
    }
}


void rasterize_tile(CardStorage &out, const CardSolveOptions &o, unsigned tile) {
    const auto active = tile_rect(o, tile);
    const auto width = active.x1 - active.x0, height = active.y1 - active.y0;
    constexpr int x_samples = 3, y_samples = 2;
    const int sub_width = int(width) * x_samples;
    std::vector<Subsample> row(std::size_t(sub_width) * y_samples);
    const auto strands = make_strands(tile, o.seed);
    for (unsigned y = 0; y < height; ++y) {
        std::fill(row.begin(), row.end(), Subsample{});
        for (unsigned k = 0; k < y_samples; ++k) {
            const float v = (float(y) + (float(k) + .5f) / y_samples) / float(height);
            auto *samples = row.data() + std::size_t(k) * sub_width;
            for (const auto &s : strands) {
                if (v < s.root || v > s.tip)
                    continue;
                const float along = (v - s.root) / (s.tip - s.root);
                const float tip_pull = ramp((along - .66f) / .34f);
                const float gather = ramp(.8f * along);
                const float phase = s.phase + s.wave * v;
                const float center = std::lerp(s.offset, s.target, gather * (1.f - .78f * tip_pull) + tip_pull * .5f) +
                    s.amplitude * std::sin(phase) * std::sin(v * 3.14159265f) + s.micro * std::sin(20.f * v + phase);
                const float root_fade = .40f + .60f * ramp(along / .045f);
                const float lush_taper = .14f + .86f * std::pow(ramp((s.tip - v) / .22f), .70f);
                const float width_taper = root_fade * lush_taper;
                const float radius = std::max(s.width * width_taper, .25f / float(sub_width));
                const float opacity = ramp(along / .064f) * ramp((1.f-along) / .18f);
                const int first = std::clamp(int(std::ceil((center - radius) * sub_width - .5f)), 0, sub_width);
                const int end = std::clamp(int(std::floor((center + radius) * sub_width - .5f)) + 1, 0, sub_width);
                for (auto j = first; j < end; ++j) {
                    const float across = ((float(j) + .5f) / float(sub_width) - center) / radius;
                    const float alpha = opacity * ramp((1.f - std::abs(across)) * 4.8f);
                    if (alpha <= 0.f)
                        continue;
                    auto &p = samples[j];
                    p.alpha += alpha * (1.f - p.alpha);
                    if (alpha < .10f * p.cover)
                        continue;
                    const float nx = across * .86f;
                    const float dx_dv = (s.target-s.offset) * (3.84f * along * (1.f - .8f * along)) / (s.tip - s.root) +
                        s.amplitude * (s.wave * std::cos(phase) * std::sin(v*3.14159265f) +
                                       3.14159265f * std::sin(phase) * std::cos(v*3.14159265f)) +
                        20.f * s.micro * std::cos(20.f * v + phase);
                    p.cover = alpha;
                    p.shade = s.shade * (.78f + .22f * (1.f - across*across)) * (.77f + .23f * ramp(along * 2.2f));
                    p.depth = s.depth;
                    p.ao = .44f + .50f*s.depth + .06f*(1.f-std::abs(across));
                    p.normal = unit({nx, -nx * dx_dv * float(width) / float(height), std::sqrt(1.f-nx*nx)});
                    p.id = s.id;
                }
            }
        }
        for (unsigned x = 0; x < width; ++x) {
            float cover = 0.f, shade = 0.f, alpha = 0.f, depth = 0.f, ao = 0.f;
            Vec3f normal{};
            const Subsample *primary = nullptr;
            for (unsigned k = 0; k < y_samples; ++k)
                for (unsigned j = 0; j < x_samples; ++j) {
                    const auto &p = row[std::size_t(k) * sub_width + x * x_samples + j];
                    alpha += p.alpha;
                    cover += p.cover;
                    shade += p.shade * p.cover;
                    depth += p.depth * p.cover;
                    ao += p.ao * p.cover;
                    normal = normal + p.normal * p.cover;
                    if (!primary || std::pair{p.cover, p.depth} > std::pair{primary->cover, primary->depth})
                        primary = &p;
                }
            const auto index = 4 * (std::size_t(y + active.y0) * o.atlas_width + x + active.x0);
            out.pixels[0][index+3] = byte(alpha / float(x_samples * y_samples));
            if (cover <= 0.f)
                continue;
            // Keep the authored strand luminance in a clean ash/chroma-balanced
            // range before encoding the base plane as sRGB.
            const float linear_shade = std::clamp(shade / cover, .46f, 1.f);
            const auto rgb = byte(srgb(linear_shade));
            std::fill_n(out.pixels[0].data() + index, 3, rgb);
            const auto n = unit(normal);
            out.pixels[1][index] = byte(.5f + .5f*n.x);
            out.pixels[1][index+1] = byte(.5f + .5f*n.y);
            out.pixels[1][index+2] = byte(.5f + .5f*n.z);
            out.pixels[2][index] = primary->id;
            out.pixels[2][index+2] = byte(depth / cover);
            out.pixels[2][index+3] = byte(ao / cover);
        }
    }
    dilate_tile(out, o, tile, active);
}

void bake_atlas(CardStorage &out, const CardSolveOptions &o, std::uint32_t threads) {
    constexpr std::array semantics{AH_CARD_RGBA8_BASE_ALPHA_SRGB, AH_CARD_RGBA8_TANGENT_NORMAL_LINEAR,
                                   AH_CARD_RGBA8_DATA_ID_ROOT_DEPTH_AO_LINEAR};
    const auto stride = o.atlas_width * 4;
    const auto bytes = std::uint64_t(stride) * o.atlas_height;
    for (unsigned i = 0; i < semantics.size(); ++i) {
        out.pixels[i].resize(std::size_t(bytes));
        out.atlas_planes[i] = {std::uint32_t(semantics[i]), AH_CARD_FORMAT_RGBA8,
            o.atlas_width, o.atlas_height, stride, MTG_ROW_V0_FIRST, bytes, out.pixels[i].data()};
    }
    parallel_ranges(AH_CARD_TILE_COUNT_V1, threads, 1, [&](auto first, auto end) {
        for (auto i = first; i < end; ++i)
            rasterize_tile(out, o, unsigned(i));
    });
}
} // namespace

#if defined(MTG_BUILD_CARDS_V2)
namespace wlr {
// Oblique seams may cross in a shingle. Near-coplanar contact can shimmer over an area.
bool loft_layer_conflict(const std::array<Vec3f, 3> &triangle, const CanonicalMesh &mesh,
                         const TriangleBvh &bvh, float clearance) {
    return barrier_touch(triangle, bounds(triangle), mesh, bvh, clearance, 0, true);
}
bool loft_barrier_touch(const std::array<Vec3f, 3> &triangle, const CanonicalMesh &mesh,
                        const TriangleBvh &bvh, float clearance) {
    return barrier_touch(triangle, bounds(triangle), mesh, bvh, clearance);
}
} // namespace wlr
#endif

void fit_cards(const MeshView &mesh, const SourceAnalysis &a, const FlowAndFeatures &flow,
               const SolveOptions &solve, const GroomDraft &draft, const CardWitnesses &witnesses,
               const CardSolveOptions &cards, CardStorage &out) {
    const auto columns = cards.flags & AH_CARD_FLAT ? 2u : cards.flags & AH_CARD_VFOLD ? 3u : 4u;
    const auto mm = a.frame.canonical_mm(1.f);
    const float lock_cell_size = 18.f * mm;
    const auto locks = index_locks(draft, lock_cell_size);
    const FitContext ctx{mesh, a, flow, solve, draft, witnesses, cards, locks, mm,
                         std::max(.25f, solve.head_clearance_mm) * mm, lock_cell_size, columns};
    const float lod = float(cards.triangle_budget - 5000) / 30000.f;
    Coverage coverage(std::lerp(17.f, 10.f, lod) * mm);
    std::array<unsigned, layer_count + 1> tris_by_layer{};
    const auto emit = [&](const FittedCard &card, std::uint32_t guide, unsigned layer) {
        if (guide >= draft.guide_curve_count)
            throw SolveError(MTG_INTERNAL_ERROR, "Card does not reference a final groom guide");
        if (layer < layer_count)
            coverage.visit(card.coverage_samples, layer);
        const auto base = std::uint32_t(out.vertices.size());
        const auto first = std::uint32_t(out.indices.size());
        const auto count = unsigned(card.indices.size());
        out.vertices.insert(out.vertices.end(), card.vertices.begin(), card.vertices.end());
        for (const auto i : card.indices)
            out.indices.push_back(base + i);
        out.cards.push_back({base, std::uint32_t(card.vertices.size()), first, count,
                             guide, card.tile, layer, card.flags});
        tris_by_layer[layer] += count / 3;
        return count / 3;
    };
    const auto emit_courses = [&](std::vector<FittedCourse> courses, unsigned budget, unsigned layer) {
        std::stable_sort(courses.begin(), courses.end(), [](const auto &x, const auto &y) { return x.priority > y.priority; });
        const auto start = budget;
        for (const auto &course : courses)
            if (course.card.indices.size() / 3 <= budget)
                budget -= emit(course.card, course.guide, layer);
        return start - budget;
    };
    const auto lining = emit_courses(fit_scalp_lining(ctx), cards.triangle_budget * 30 / 100, AH_CARD_LAYER_LINING);
    const auto plumes = emit_courses(fit_plume_wrapping(ctx), cards.triangle_budget * 30 / 100, AH_CARD_LAYER_BASE);
    const unsigned guide_budget = cards.triangle_budget - lining - plumes;
    const auto candidates = cluster(ctx, coverage);
    std::array<std::priority_queue<RankedCandidate>, layer_count> next;
    for (unsigned layer = 0; layer < layer_count; ++layer)
        for (std::size_t i = 0; i < candidates[layer].size(); ++i) {
            const auto &c = candidates[layer][i];
            next[layer].push({coverage.score(c), c.random_key, i});
        }
    std::array<std::map<RouteCell, unsigned>, layer_count> occupancy;
    std::array<std::map<std::uint32_t, unsigned>, layer_count> route_count;
    const float spacing = std::lerp(6.f, 3.4f, lod) * mm;
    const unsigned min_tris = (columns - 1) * 6;
    auto consume = [&](unsigned layer, unsigned budget) {
        auto &queue = next[layer];
        while (budget >= min_tris && !queue.empty()) {
            auto entry = queue.top();
            queue.pop();
            const auto &c = candidates[layer][entry.index];
            entry.score = coverage.score(c);
            if (!queue.empty() && entry < queue.top()) {
                queue.push(entry);
                continue;
            }
            if (c.route != no_route && route_count[layer][c.route] >= 3)
                continue;
            auto card = fit(ctx, c, budget);
            if (!card)
                continue;
            const auto &curve = draft.curves[c.curve];
            const RouteCell key{spatial_cell(card->root, spacing), spatial_cell(card->mid, spacing), curve.source_component};
            auto &density = occupancy[layer][key];
            if (density >= 2)
                continue;
            ++density;
            if (c.route != no_route)
                ++route_count[layer][c.route];
            budget -= emit(*card, std::uint32_t(curve.guide_curve_index), layer);
        }
        return budget;
    };
    const auto base = guide_budget * 35 / 100, body = guide_budget * 45 / 100;
    unsigned spare = consume(AH_CARD_LAYER_BASE, base);
    spare += consume(AH_CARD_LAYER_BODY, body);
    spare += consume(AH_CARD_LAYER_BREAKUP, guide_budget - base - body);
    // Redistribute unused capacity only to other swept-clear, fitted candidates.
    for (const auto layer : {AH_CARD_LAYER_BODY, AH_CARD_LAYER_BASE, AH_CARD_LAYER_BREAKUP})
        spare = consume(layer, spare);
    const auto visible_layers = std::span(tris_by_layer).first(layer_count);
    if (std::ranges::all_of(visible_layers, [](unsigned n) { return n == 0; }))
        throw SolveError(MTG_NO_GROOM, "No visible shaft supports a swept-clear hair card");
    if (std::ranges::any_of(visible_layers, [](unsigned n) { return n == 0; }))
        out.flags |= AH_CARDS_OUTPUT_PARTIAL_LAYERS;
    if (out.indices.size() / 3 < cards.triangle_budget * 4 / 5)
        out.flags |= AH_CARDS_OUTPUT_REDUCED_DENSITY;
    if (!(cards.flags & AH_CARD_SKIP_BUILTIN_ATLAS))
        bake_atlas(out, cards, solve.thread_count);
}
} // namespace mtg

