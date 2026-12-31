#if defined(_MSC_VER) && !defined(_CRT_SECURE_NO_WARNINGS)
#define _CRT_SECURE_NO_WARNINGS
#endif

#include <cmath> // INFINITY in groom_internal.hpp

#include "geodesic_internal.hpp"
#include "precision_internal.hpp"

#include "gpu_surface_accel.hpp"

#include <bit>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <numbers>
#include <numeric>
#include <ostream>
#include <tuple>
#include <unordered_map>

namespace mtg {
using namespace geodesic_detail;

namespace {

// The cranial shell must actually cover the follicle. Use the radial column
// from the fitted head, so slanted scalp normals near a fade cannot borrow
// overhanging hair from an adjacent tier.
struct FollicleSeat {
    SurfaceHit wall;
    Vec3f axis;
    float thickness;
};

SurfaceHit undercoat_gpu_hit(const GpuUndercoatResult &result) {
    return {{result.face, {1.f - (result.u + result.v), result.u, result.v}},
            {result.hx, result.hy, result.hz}, {result.nx, result.ny, result.nz}, result.distance};
}

std::optional<FollicleSeat> follicle_seat(const SourceAnalysis &a, Vec3f root) {
    const auto axis = unit(root - a.cranial.head_center);
    const float r = a.cranial.skull_radius;
    const float mm = a.frame.canonical_mm(1);
    const float inset = .12f * mm;
    const auto wall = ray_cast(a.mesh, a.exterior_bvh, root - axis * inset, axis, .43f * r);
    if (!wall || dot(wall->normal, axis) < .18f || crosses_cavity(a, root, wall->position))
        return {};
    return FollicleSeat{*wall, axis, std::max(0.f, wall->distance - inset)};
}

// A roof witnesses coverage. A lining can lie between the follicle and the
// roof, so the actual strand path must check the lining independently.
std::optional<FollicleSeat> authored_roof(const SourceAnalysis &a, Vec3f root, Vec3f normal) {
    const float reach = authored_roof_reach * a.cranial.skull_radius;
    const float inset = a.frame.scene_mm(.08f);
    const auto column = [&](Vec3f axis) -> std::optional<FollicleSeat> {
        const auto accept = [&](const std::optional<SurfaceHit> &wall) -> std::optional<FollicleSeat> {
            if (!wall || dot(wall->normal, axis) <= .18f)
                return {};
            const float depth = dot(wall->position - root, axis);
            if (depth < -inset)
                return {};
            auto roof = *wall;
            roof.distance = std::max(0.f, depth);
            return FollicleSeat{roof, axis, roof.distance};
        };
        if (const auto wall = accept(ray_cast(a.mesh, a.exterior_bvh, root - axis * inset, axis, reach + inset)))
            return wall;
        // A back-facing inner wall can be the first hit looking out. Verify
        // the same column from outside before trying a second direction.
        return accept(ray_cast(a.mesh, a.exterior_bvh, root + axis * reach, axis * -1.f, reach + inset));
    };
    if (const auto wall = column(normal))
        return wall;
    const auto radial = unit(root - a.cranial.head_center);
    const float alignment = dot(normal, radial);
    return alignment >= .70f && alignment < .995f ? column(unit(normal + radial)) : std::nullopt;
}

std::optional<SurfaceHit> follicle_footprint(const SourceAnalysis &a, Vec3f root, const ScalpPin *pin = nullptr) {
    const auto axis = unit(root - a.cranial.head_center);
    const float mm = a.frame.canonical_mm(1);
    const float reach = .63f * a.cranial.skull_radius;
    if (a.scalp.is_explicit) {
        if (pin && pin->triangle >= 0) {
            const auto roof = authored_roof(a, root, scalp_normal(a, *pin));
            return roof ? std::optional(roof->wall) : std::nullopt;
        }
        const auto bed = project_explicit_scalp(a.scalp, root, .15f * mm,
            {invalid_id, {}, -1.f, .05f * mm});
        if (!bed)
            return {};
        const auto roof = authored_roof(a, bed->position, scalp_normal(a, bed->pin));
        return roof ? std::optional(roof->wall) : std::nullopt;
    }
    if (auto hit = ray_cast(a.mesh, a.exterior_bvh, root - axis * (.33f * mm), axis, reach))
        return hit;
    // The inset chart can start just past a faceted edge. Check the same
    // column in reverse so an uncovered neighboring column stays empty.
    return ray_cast(a.mesh, a.exterior_bvh, root + axis * (.45f * mm), axis * -1.f, 2.05f * mm);
}

// A fitted skin can sit well inside a thick side lock. Find that roof
// along the follicle column while keeping the face aperture bare.
std::optional<FollicleSeat> head_bed_seat(const SourceAnalysis &a, Vec3f root) {
    if (!a.explicit_head || !a.explicit_head->closed_oriented || aperture_zone(a, root))
        return {};
    const auto axis = unit(root - a.cranial.head_center);
    const float r = a.cranial.skull_radius;
    const float mm = a.frame.canonical_mm(1.f);
    const auto outside = root + axis * (.86f * r);
    const auto roof = ray_cast(a.mesh, a.exterior_bvh, outside, axis * -1.f, .86f * r);
    if (!roof || dot(roof->normal, axis) < .20f)
        return {};
    const auto height = dot(roof->position - root, axis);
    // The roof is a coverage witness. The fiber itself follows the scalp
    // and tests every step against the cavity barrier.
    if (height < 9.f * mm)
        return {};
    return FollicleSeat{*roof, axis, height};
}

bool covered_follicle(const SourceAnalysis &a, Vec3f root) {
    return follicle_footprint(a, root).has_value();
}

std::optional<FollicleSeat> isolated_thin_tier(const SourceAnalysis &a, Vec3f root, SurfaceHit local) {
    // A thin exterior lock well above authored skin is part of the loft,
    // not a short-hair tier sitting against the scalp.
    if (a.scalp.is_explicit && length(local.position - root) > a.frame.scene_mm(authored_loft_min_scene_mm))
        return {};
    const auto head = a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    const float mm = a.frame.canonical_mm(1);
    const auto axis = unit(root - head);
    if (root.z > head.z + .73f * r)
        return {};

    const auto shell_depth = [&](const SurfaceHit &outer, float reach) -> float {
        const auto start = outer.position - outer.normal * (.12f * mm);
        auto inner = ray_cast(a.mesh, a.exterior_bvh, start, outer.normal * -1.f, reach, outer.ref.face);
        const auto lining = ray_cast(a.mesh, a.cavity_barrier_bvh, start, outer.normal * -1.f, reach);
        if (lining && (!inner || lining->distance < inner->distance))
            inner = lining;
        return inner && dot(inner->normal, outer.normal) < -.43f ? inner->distance + .12f * mm : 0.f;
    };

    // A grazing column can strike the closing lip instead of the sidewall.
    // Confirm a break above it and paired walls in a nearby lower column.
    if (axis.z < .55f && local.normal.z > .52f && dot(local.normal, axis) < .24f) {
        const float radius = length(local.position - head);
        const auto at = [&](float rise) {
            const auto ray = unit(axis + Vec3f{0, 0, rise});
            return ray_cast(a.mesh, a.exterior_bvh, head + ray * (radius + .16f * r), ray * -1.f, .31f * r);
        };
        if (!at(.085f) || !at(.155f)) {
            for (float dip : {.075f, .135f, .22f}) {
                const auto below = unit(axis - Vec3f{0, 0, dip});
                const auto outer = at(-dip);
                if (!outer || dot(outer->normal, below) < .30f || length(local.position - outer->position) > .28f * r)
                    continue;
                const float thickness = shell_depth(*outer, 6.25f * mm);
                if (thickness > 0.f)
                    return FollicleSeat{*outer, below, std::min(thickness, 4.1f * mm)};
            }
        }
    }

    // Measure near the shell. The fitted scalp may be much farther inboard
    // on one side of the head, and an oblique ray overstates thickness there.
    if (const auto outer = ray_cast(a.mesh, a.exterior_bvh,
                                    local.position + axis * (6.7f * mm), axis * -1.f, 7.4f * mm);
        outer && dot(outer->normal, axis) > .27f)
        local = *outer;
    if (dot(local.normal, axis) < .24f)
        return {};
    const float thickness = shell_depth(local, 4.35f * mm);
    if (thickness == 0.f)
        return {};
    const auto component = a.faces[local.ref.face].component;
    const float radius = length(local.position - head);
    for (float rise : {.13f, .25f, .39f, .53f}) {
        const auto ray = unit(axis + Vec3f{0, 0, rise});
        const auto wall = ray_cast(a.mesh, a.exterior_bvh, head + ray * (radius + .33f * r), ray * -1.f, .62f * r);
        if (!wall || a.faces[wall->ref.face].component != component)
            return FollicleSeat{local, axis, std::min(thickness, 4.1f * mm)};
    }
    return {};
}

// For a thick cover, fill against its outer layer when the whole radial
// column belongs to the same shell. A thin inner hit always caps the height.
FollicleSeat visible_seat(const SourceAnalysis &a, Vec3f root, FollicleSeat inner) {
    const float mm = a.frame.canonical_mm(1);
    const float r = a.cranial.skull_radius;
    if (inner.thickness < 4.2f * mm)
        return inner;
    const auto relative = root - a.cranial.head_center;
    const float reach = .80f * r;
    const auto from_outside = [&](Vec3f axis) -> std::optional<FollicleSeat> {
        const auto outer = ray_cast(a.mesh, a.exterior_bvh, root + axis * reach, axis * -1.f, reach);
        if (!outer || dot(outer->normal, axis) < .22f ||
            a.faces[outer->ref.face].component != a.faces[inner.wall.ref.face].component ||
            crosses_cavity(a, root, outer->position))
            return {};
        return FollicleSeat{*outer, axis, reach - outer->distance};
    };
    // The scalp is inset along an ellipsoid, while the authored cap may be
    // steep. Use the direction of its exposed wall for seam fill.
    if (relative.x < -.51f * r && std::abs(relative.y) < .64f * r && relative.z < .65f * r) {
        if (const auto rear = from_outside({-1, 0, 0}))
            return *rear;
    } else if (relative.z > .53f * r) {
        if (const auto top = from_outside({0, 0, 1}); top && top->thickness < .37f * r)
            return *top;
    }
    const auto outer = from_outside(inner.axis);
    return outer && outer->thickness > inner.thickness ? *outer : inner;
}

// Insert-only proximity test. Bucket chains use one-based indices so grid
// growth never invalidates a link. Only existence matters, never hit order.
struct FollicleGrid {
    struct Entry {
        Cell cell;
        Vec3f position;
        std::uint32_t next;
    };
    float inverse;
    std::vector<std::uint32_t> heads;
    std::vector<Entry> entries;

    explicit FollicleGrid(float spacing, std::size_t expected = 0)
        : inverse(1.f / spacing), heads(std::bit_ceil(std::max<std::size_t>(16, expected * 2))) {
        entries.reserve(expected);
    }

    std::size_t bucket(Cell c) const {
        const auto hash = std::uint32_t(c.x) * 73856093u ^ std::uint32_t(c.y) * 19349663u ^
                          std::uint32_t(c.z) * 83492791u;
        return hash & (heads.size() - 1);
    }

    bool clear(Vec3f p, float spacing) const {
        const auto c = cell_at(p, inverse);
        const float distance2 = spacing * spacing;
        for (int z = -1; z <= 1; ++z)
            for (int y = -1; y <= 1; ++y)
                for (int x = -1; x <= 1; ++x) {
                    const Cell key{c.x + x, c.y + y, c.z + z};
                    for (auto i = heads[bucket(key)]; i; ) {
                        const auto &entry = entries[i - 1];
                        if (entry.cell == key) {
                            const auto delta = p - entry.position;
                            if (dot(delta, delta) < distance2)
                                return false;
                        }
                        i = entry.next;
                    }
                }
        return true;
    }

    void add(Vec3f p) {
        if (entries.size() >= heads.size() / 2) {
            heads.assign(heads.size() * 2, 0);
            std::uint32_t index = 0;
            for (auto &entry : entries) {
                auto &head = heads[bucket(entry.cell)];
                entry.next = head;
                head = ++index;
            }
        }
        const auto cell = cell_at(p, inverse);
        auto &head = heads[bucket(cell)];
        entries.push_back({cell, p, head});
        head = static_cast<std::uint32_t>(entries.size());
    }
};

struct UndercoatMatch {
    ScalpPin pin;
    FollicleSeat seat;
    std::uint32_t id;
    float priority;
    bool sparse;
    bool surface_seed{};
    bool head_bed{};
    bool authored_loft{};
    bool seam{};
};

// A recessed source witness sometimes sits alongside the scalp chart. A
// short oblique fiber can meet that witness without following a distant roof.
bool grow_recessed_bed(const SourceAnalysis &a, const SolveOptions &o, const UndercoatMatch &match,
                      float variation, RootedFiber &fiber) {
    const auto root = scalp_pin_position(a.scalp, match.pin);
    const auto &wall = match.seat.wall;
    const float mm = a.frame.canonical_mm(1);
    const auto end = wall.position - wall.normal * (std::lerp(.06f, .27f, variation) * mm);
    const auto distance = length(end - root) / mm;
    if (distance < 3.4f || distance > 12.f || !scalp_approach_supported(a, root, end))
        return false;
    const auto n = scalp_normal(a, match.pin);
    const auto &ref = wall.ref;
    fiber.gather = 2;
    const float radius = o.root_radius_mm * mm;
    fiber.points.clear();
    for (float u : {0.f, .18f, .36f, 1.f}) {
        const auto point = mix(root, end, u);
        if (u > 0.f && ((a.explicit_head && !explicit_head_clear(a, point, 0.f)) ||
            open_barrier_crossed(a, fiber.points.back().sample.position, point)))
            return false;
        fiber.points.push_back({{point, unit(mix(n, wall.normal, u)), ref},
                                u < 1.f ? radius : o.tip_radius_mm * mm, .55f, 0.f});
    }
    // Lay the remaining shaft along the measured wall. The oblique scalp
    // approach alone reaches the patch as a dot and leaves a visible seam.
    if (match.seat.thickness >= 4.2f * mm) {
        const auto component = a.faces[wall.ref.face].component;
        const auto visible_tip = o.tip_radius_mm * mm;
        const auto target = std::lerp(12.f, 22.f, variation) * mm;
        float exterior_length = length(fiber.points.back().sample.position - fiber.points[2].sample.position);
        for (unsigned j = 0; j < 8 && exterior_length < target; ++j) {
            const auto last = fiber.points.back().sample;
            const auto prior = fiber.points[fiber.points.size() - 2].sample.position;
            const auto before = last.position - prior;
            const auto advance = unit(before);
            const auto tangent = unit(advance - last.outward * dot(advance, last.outward));
            const SurfaceFilter filter{last.outward, .45f, component};
            bool extended = false;
            for (float stride : {4.3f, 3.2f, 2.35f}) {
                for (float bend : {.56f, .25f, .88f}) {
                    const auto aim = last.position + unit(mix(advance, tangent, bend)) * (stride * mm);
                    const auto seat = nearest_exterior(a, aim, 1.65f * mm, filter);
                    if (!seat)
                        continue;
                    const auto point = seat->position + seat->normal * (.12f * mm);
                    const auto step = point - last.position;
                    const float chord = length(step);
                    if (chord < 2.02f * mm || chord > 6.25f * mm || dot(advance, unit(step)) < .868f ||
                        crosses_part(a, last.position, point) || crosses_cavity(a, last.position, point) ||
                        !source_span_supported(a, last.position, point, 1.85f * mm, component) ||
                        (a.explicit_head && (!explicit_head_clear(a, point, 0.f) || !explicit_head_clear(a, mix(last.position, point, .5f), 0.f))))
                        continue;
                    fiber.points.back().radius = radius;
                    fiber.points.push_back({{point, seat->normal, seat->ref}, visible_tip, .55f, 0.f});
                    exterior_length += chord;
                    extended = true;
                    break;
                }
                if (extended)
                    break;
            }
            if (!extended)
                break;
        }
    }
    return true;
}

// A sparse patch on the shell needs a stroke through its actual surface
// witness. Start the follicle upstream so its rise and exterior tangent agree.
std::optional<ScalpPin> grow_wall_fill(const SourceAnalysis &a, const FlowAndFeatures &f,
                                      const SolveOptions &o, const UndercoatMatch &match,
                                      float variation, RootedFiber &fiber) {
    const float mm = a.frame.canonical_mm(1), r = a.cranial.skull_radius;
    const auto wall = match.seat.wall;
    const auto from_head = wall.position - a.cranial.head_center;
    const bool rear = from_head.x < -.61f * r && std::abs(from_head.y) < .52f * r;
    const bool thin = match.seat.thickness < 4.2f * mm;
    if ((thin && !match.surface_seed) || (!rear && from_head.z < .66f * r))
        return {};
    const auto project = [](Vec3f dir, Vec3f normal) { return unit(dir - normal * dot(dir, normal)); };
    auto tangent = project(f.flow[wall.ref.face].tangent_axis, wall.normal);
    const auto drift = rear ? project({-.24f, -.45f * from_head.y / r, -1.f}, wall.normal) :
        scalp_flow(a, wall.position, wall.normal);
    if (dot(tangent, drift) < 0.f)
        tangent = tangent * -1.f;
    tangent = unit(mix(drift, tangent, rear ? .28f : .58f));
    if (length(tangent) < .5f)
        return {};
    const auto comp = a.faces[wall.ref.face].component;
    const SurfaceFilter filter{{}, -1.f, comp};
    const auto seat = wall.position - wall.normal * (.38f * mm);
    const auto &source_pin = match.pin;
    const auto source_root = scalp_pin_position(a.scalp, source_pin);
    const auto depth = match.seat.thickness;
    const auto radius = o.root_radius_mm * mm;
    const auto allowed = [&](Vec3f from, Vec3f to) {
        return !crosses_cavity(a, from, to) && !crosses_part(a, from, to) && !open_barrier_crossed(a, from, to) &&
            (!a.explicit_head || (explicit_head_clear(a, to, 0.f) && explicit_head_clear(a, mix(from, to, .5f), 0.f)));
    };
    auto &path = fiber.points;
    const auto fair = [&](Vec3f next) {
        if (path.size() < 2)
            return true;
        const auto back = path.back().sample.position;
        const auto v = back - path[path.size() - 2].sample.position, w = next - back;
        const float chord = length(w);
        const float mean = .5f * (length(v) + chord) / mm;
        return chord >= 2.012f * mm && chord <= 25.98f * mm &&
            dot(unit(v), unit(w)) > std::cos(std::min(.69f, .088f * mean));
    };
    for (float pullback : {1.20f, 1.65f, .78f, .42f, 0.f}) {
        const auto upstream = region_pin(a, source_root - tangent * std::min(.23f * r, depth * pullback), .12f * r, {}, &source_pin);
        if (!upstream)
            continue;
        const auto root = scalp_pin_position(a.scalp, *upstream);
        const auto delta = seat - root;
        const float gap = length(delta);
        if (gap < 5.f * mm || gap > .57f * r)
            continue;
        const auto root_seat = follicle_seat(a, root);
        if (!allowed(root, seat))
            continue;
        if (match.surface_seed) {
            if (!covered_follicle(a, root) || !scalp_approach_supported(a, root, seat) ||
                (!thin && root_seat && root_seat->thickness < 4.2f * mm))
                continue;
        } else if (!root_seat || root_seat->thickness < 4.2f * mm ||
                   a.faces[root_seat->wall.ref.face].component != comp) {
            continue;
        }
        const auto normal = scalp_normal(a, *upstream);
        const auto initial = match.surface_seed ? unit(unit(delta) * .82f + normal * .18f) :
            unit(unit(delta) * .48f + normal * .52f);
        const auto first = initial * (.43f * gap), second = tangent * (.37f * gap);
        const unsigned controls = std::clamp(unsigned(std::ceil(gap / (6.2f * mm))), 2u, 7u);
        path.clear();
        path.push_back({{root, normal, wall.ref}, radius, .55f, 0.f});
        for (unsigned j = 1; j <= controls; ++j) {
            const float t = float(j) / controls, v = 1.f - t;
            const auto pos = root + delta * (t * t * (3.f - 2.f * t)) + (first * v - second * t) * (3.f * v * t);
            if (!allowed(path.back().sample.position, pos) || !fair(pos))
                break;
            path.push_back({{pos, unit(mix(normal, wall.normal, t)), wall.ref}, radius, .55f, 0.f});
        }
        if (path.size() != controls + 1)
            continue;
        fiber.gather = controls;
        auto heading = tangent;
        const float step = thin ? 2.85f * mm : (5.f + .8f * variation) * mm;
        const unsigned limit = thin ? 2u : rear ? unsigned(std::ceil(1.40f * r / step)) : 7u;
        for (unsigned j = 0; j < limit; ++j) {
            const auto &last = path.back().sample;
            const auto predicted = last.position + heading * step;
            auto hit = nearest_exterior(a, predicted, 2.9f * mm, filter);
            if (rear && heading.z < -.32f && predicted.z > a.cranial.head_center.z - 1.50f * r) {
                const auto front = Vec3f{a.cranial.head_center.x - 1.92f * r, predicted.y, predicted.z};
                const auto rear_wall = ray_cast(a.mesh, a.exterior_bvh, front, {1, 0, 0}, .77f * r);
                if (rear_wall && a.faces[rear_wall->ref.face].component == comp &&
                    length(rear_wall->position - predicted) < 3.1f * mm && rear_wall->normal.x < -.42f)
                    hit = rear_wall;
            }
            if (!hit || dot(hit->normal, last.outward) < .68f)
                break;
            const auto pos = hit->position - hit->normal * (.38f * mm);
            if (!fair(pos) || !allowed(last.position, pos) || !source_span_supported(a, last.position, pos, 2.6f * mm, comp))
                break;
            path.push_back({{pos, hit->normal, hit->ref}, radius, .55f, 0.f});
            heading = project(heading, hit->normal);
        }
        if (path.size() <= controls + 1)
            continue;
        for (unsigned j = controls; j < path.size(); ++j) {
            const auto t = float(j - controls) / float(path.size() - controls - 1);
            path[j].radius = std::lerp(radius, o.tip_radius_mm * mm, t * t);
        }
        return upstream;
    }
    return {};
}

// Continue down the outside of a continuous rear wall. A direct line from
// the scalp to a distal curtain would cut through the cavity. Keep the
// existing covered takeoff and certify each new segment along the shell.
void extend_rear_undercoat(const SourceAnalysis &a, Vec3f root, RootedFiber &fiber) {
    const float mm = a.frame.canonical_mm(1), r = a.cranial.skull_radius;
    const auto hc = a.cranial.head_center;
    const auto from_head = root - hc;
    if (from_head.x > -.51f * r || std::abs(from_head.y) > .58f * r)
        return;
    const auto root_seat = follicle_seat(a, root);
    if (!root_seat || root_seat->thickness < 4.2f * mm)
        return;
    auto &path = fiber.points;
    const float tip_radius = path.back().radius;
    const float base = path[fiber.gather].radius;
    const auto initial = path[fiber.gather].sample.position.z;
    const auto component = a.faces[path.back().sample.support.face].component;
    const SurfaceFilter filter{{}, -1.f, component};
    const std::array<float, 3> strides{5.6f, 4.3f, 3.1f};
    while (path.size() < 46) {
        const auto last = path.back().sample;
        const auto previous = path[path.size() - 2].sample.position;
        const auto delta = last.position - previous;
        const auto direction = unit(delta);
        if (last.position.x > hc.x - .78f * r || last.position.z < hc.z - 1.32f * r ||
            initial - last.position.z > 1.88f * r || direction.z > -.37f)
            break;
        bool extended = false;
        for (float stride : strides) {
            const float z = last.position.z - stride * mm;
            const float advance = (last.position.z - z) / -direction.z;
            const float along = direction.y * advance;
            const std::array y_steps{0.f, .30f * along, .65f * along, along,
                                     along + .8f * mm, along - .8f * mm, along + 1.65f * mm, along - 1.65f * mm};
            for (float lateral : y_steps) {
                const float y = last.position.y + lateral;
                const auto origin = Vec3f{hc.x - 2.03f * r, y, z};
                const auto wall = ray_cast(a.mesh, a.exterior_bvh, origin, {1, 0, 0}, 1.18f * r);
                if (!wall || wall->normal.x > -.32f || a.faces[wall->ref.face].component != component)
                    continue;
                // Allow a small outward seat when the shell and liner touch.
                for (float offset : {-.26f, .22f, .48f}) {
                    const auto point = wall->position + wall->normal * (offset * mm);
                    const auto step = point - last.position;
                    const float span = length(step) / mm;
                    if (span < 2.015f || span > 13.f ||
                        dot(direction, unit(step)) < std::cos(std::min(.68f, .088f * .5f * (span + length(delta) / mm))) ||
                        crosses_cavity(a, last.position, point) || !source_span_supported(a, last.position, point, 2.45f * mm, component))
                        continue;
                    if (a.explicit_head && !explicit_head_clear(a, point, 0.f))
                        continue;
                    path.back().radius = base;
                    path.push_back({{point, wall->normal, wall->ref}, tip_radius, .55f, 0.f});
                    extended = true;
                    break;
                }
                if (extended)
                    break;
            }
            if (extended)
                break;
        }
        if (!extended)
            break;
    }
}

bool grow_conformal_undercoat(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o,
                             ScalpPin pin, const FollicleSeat &start, float variation, RootedFiber &fiber) {
    const float mm = a.frame.canonical_mm(1);
    const auto root = scalp_pin_position(a.scalp, pin);
    const auto n = scalp_normal(a, pin);
    const auto component = a.faces[start.wall.ref.face].component;
    const bool thin = start.thickness < 4.2f * mm;
    const auto p = root - a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    const bool rear = p.x < -.58f * r && std::abs(p.y) < .64f * r;
    // A bun gather is a signed target, not a generic gravity direction. The
    // conformal fallback used to inherit a locally flipped cap tangent here,
    // sending measured upper-crown roots down the visible parietal wall and
    // terminating them as a chopped comb. Keep seam fill on the directed
    // route toward the bun until it reaches the gathered region.
    const bool bun_gather = f.has_updo_bun &&
        (f.gather_domain(p, r) || (p.x < .72f * r && p.z > .20f * r)) &&
        length(root - f.updo_gather) > .30f * r;
    auto drift = scalp_flow(a, root, n);
    if (rear) {
        // Under the rear canopy follow the cap toward the nape.
        const Vec3f down{-.27f, -.34f * p.y / r, -1.f};
        drift = unit(down - n * dot(down, n));
    }
    auto heading = f.flow[start.wall.ref.face].tangent_axis;
    heading = unit(heading - n * dot(n, heading));
    if (bun_gather) {
        const auto delta = f.updo_gather - root;
        // Use the gather's signed rearward bank, but keep the local cap's
        // shallow rise instead of aiming at the elevated coil center.
        const auto target = Vec3f{delta.x, delta.y, .05f * r};
        const auto pull = unit(target - n * dot(target, n));
        if (length(pull) > .45f) {
            drift = pull;
            heading = pull;
        }
    }
    if (dot(heading, drift) < 0.f)
        heading = heading * -1.f;
    const float follow = bun_gather ? .12f : (rear ? .28f : .60f);
    heading = unit(mix(drift, heading, follow) + cross(n, drift) * ((variation - .5f) * .40f));
    if (length(heading) < .5f)
        return false;
    // Conformal fallback is an inner fill, not a new visible crown lock. At
    // crown/temple seams a locally flipped face can point it almost straight
    // out of the shell; bias that fallback into the canonical rearward
    // parietal flow before it is allowed to cross a component boundary.
    if (!rear && heading.z > .30f) {
        auto parietal = unit(Vec3f{-1.f, -.28f * p.y / r, .05f} - n *
                             dot(Vec3f{-1.f, -.28f * p.y / r, .05f}, n));
        if (length(parietal) > .5f)
            heading = unit(mix(heading, parietal, std::clamp((heading.z - .30f) / .55f, .45f, .78f)));
    }

    const float spacing = (thin ? 2.65f : 3.9f) * mm;
    const float reach = thin ? 7.95f * mm : (rear ? std::lerp(.46f, .80f, variation) * r :
        std::min(42.f * mm, std::max(19.f * mm, start.thickness * std::lerp(1.5f, 2.2f, variation))));
    const unsigned steps = std::max(3u, unsigned(std::floor(reach / spacing)));
    auto &out = fiber.points;
    out.clear();
    out.push_back({{root, n, start.wall.ref}, o.root_radius_mm * mm, .55f, 0.f});
    fiber.gather = 2;
    Vec3f scalp_point = root;
    FollicleSeat prior = start;
    const auto valid_step = [&](Vec3f from, Vec3f to) {
        return !crosses_cavity(a, from, to) && !open_barrier_crossed(a, from, to) &&
            (!a.explicit_head || (explicit_head_clear(a, to, 0.f) && explicit_head_clear(a, mix(from, to, .5f), 0.f)));
    };
    const auto fair_step = [&](Vec3f next) {
        if (out.size() < 2)
            return true;
        const auto p = out.back().sample.position;
        const auto in = p - out[out.size() - 2].sample.position, step = next - p;
        const float mean = .5f * (length(in) + length(step)) / mm;
        const float max_turn = std::min(.68f, .089f * mean);
        return dot(unit(in), unit(step)) >= std::cos(max_turn);
    };
    for (unsigned j = 1; j <= steps; ++j) {
        const auto next_pin = region_pin(a, scalp_point + heading * spacing, spacing, {}, &pin);
        if (!next_pin)
            break;
        const auto next = scalp_pin_position(a.scalp, *next_pin);
        auto seat = follicle_seat(a, next);
        if (seat)
            *seat = visible_seat(a, next, *seat);
        const auto middle = region_pin(a, mix(scalp_point, next, .5f), spacing, {}, &pin);
        const auto mid_seat = middle ? follicle_seat(a, scalp_pin_position(a.scalp, *middle)) : std::nullopt;
        if (!seat || !mid_seat || a.faces[seat->wall.ref.face].component != component ||
            a.faces[mid_seat->wall.ref.face].component != component ||
            std::abs(seat->thickness - prior.thickness) > (thin ? 1.75f : 7.0f) * mm ||
            (thin && seat->thickness > 5.0f * mm))
            break;
        const float depth = (1.f - std::exp(-float(j) * (thin ? .92f : .78f))) * std::lerp(.94f, 1.f, variation);
        const float cap = thin ? std::min(seat->thickness, start.thickness) : seat->thickness;
        const auto point = next + seat->axis * (std::max(0.f, cap - .18f * mm) * depth);
        const auto back = out.back().sample.position;
        const float chord = length(point - back);
        if (chord < (j > fiber.gather ? 2.015f : .65f) * mm || chord > 25.95f * mm ||
            !valid_step(back, point) || crosses_part(a, scalp_point, next))
            break;
        if (!fair_step(point))
            break;
        out.push_back({{point, seat->wall.normal, seat->wall.ref}, o.root_radius_mm * mm, .55f, 0.f});
        scalp_point = next;
        prior = *seat;
        const auto normal = scalp_normal(a, *next_pin);
        heading = unit(heading - normal * dot(heading, normal));
    }
    // The fitted scalp ends at the nape. Continue short, already seated
    // rear fill on its own measured wall to cover the foot of the seam.
    if (rear && !thin && out.size() >= 4) {
        const SurfaceFilter filter{{}, -1.f, component};
        while (out.size() <= steps + 2) {
            const auto &last = out.back().sample;
            const auto incoming = unit(last.position - out[out.size() - 2].sample.position);
            const auto predicted = last.position + incoming * spacing;
            const auto wall = nearest_exterior(a, predicted, 3.6f * mm, filter);
            if (!wall || dot(wall->normal, last.outward) < .60f)
                break;
            const auto point = wall->position - wall->normal * std::lerp(.22f, .70f, variation) * mm;
            const auto delta = point - last.position;
            const float chord = length(delta);
            if (chord < 2.014f * mm || chord > 7.f * mm || !fair_step(point) ||
                !valid_step(last.position, point) || !source_span_supported(a, last.position, point, 3.6f * mm, component))
                break;
            out.push_back({{point, wall->normal, wall->ref}, o.root_radius_mm * mm, .55f, 0.f});
        }
    }
    if (out.size() < 4)
        return false;
    // Never expose a short upward fallback at a crown seam. A valid inner
    // continuation either follows the shell or reaches the rear canopy; a
    // 4--6 point ascending return is the rejected face-flip signature.
    if (!rear && !thin && out.size() < 7) {
        const auto terminal = unit(out.back().sample.position - out.front().sample.position);
        if (terminal.z > .30f)
            return false;
    }
    for (std::size_t j = fiber.gather; j < out.size(); ++j) {
        const float u = float(j - fiber.gather) / float(out.size() - 1 - fiber.gather);
        out[j].radius = mm * std::lerp(o.root_radius_mm * (thin ? .66f : .94f), o.tip_radius_mm, u * u);
    }
    return true;
}

bool grow_head_bed(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o,
                   const UndercoatMatch &match, float phase, RootedFiber &fiber) {
    const float mm = a.frame.canonical_mm(1.f);
    const auto &head = *a.explicit_head;
    auto root = scalp_pin_position(a.scalp, match.pin);
    const auto component = a.faces[match.seat.wall.ref.face].component;
    auto normal = scalp_normal(a, match.pin);
    const auto drift = scalp_flow(a, root, normal);
    auto flow = unit(tangent(f.flow[match.seat.wall.ref.face].tangent_axis, normal));
    if (dot(flow, drift) < 0.f)
        flow = flow * -1.f;
    auto direction = unit(mix(drift, flow, .55f) + cross(normal, drift) * ((phase - .5f) * .30f));
    if (length(direction) < .5f)
        return false;
    auto &points = fiber.points;
    points.clear();
    points.push_back({{root, normal, match.seat.wall.ref}, o.root_radius_mm * mm, .50f, 0.f});
    fiber.gather = 2;
    const float step = std::lerp(3.2f, 4.2f, phase) * mm;
    const auto stages = unsigned(std::lerp(13.f, 19.f, phase));
    for (unsigned j = 1; j <= stages; ++j) {
        const auto predicted = root + direction * step;
        const auto next = region_pin(a, predicted, step, {}, &match.pin);
        auto target = next ? scalp_pin_position(a.scalp, *next) : root;
        auto next_normal = next ? scalp_normal(a, *next) : normal;
        if (dot(target - root, direction) < .6f * step) {
            // The chart's rim limits attachment, not the shaft. Follow the
            // neighboring head surface while source roof support continues.
            const auto hit = ray_cast(head.mesh, head.bvh, predicted + normal * (4.f * mm),
                                      normal * -1.f, 10.f * mm);
            if (!hit || dot(hit->normal, normal) < .65f)
                break;
            next_normal = hit->normal;
            target = hit->position + next_normal * ((o.root_radius_mm + 1.f) * mm);
        }
        const auto seat = head_bed_seat(a, target);
        if (!seat || crosses_part(a, root, target))
            break;
        if (a.faces[seat->wall.ref.face].component != component &&
            dot(seat->wall.normal, match.seat.wall.normal) < .55f)
            break;
        normal = next_normal;
        const auto rise = std::min(.28f * seat->thickness, std::lerp(6.f, 14.f, phase) * mm) * smooth(float(j) / 7.f);
        const auto point = target + seat->axis * rise;
        const auto previous = points.back().sample.position;
        const auto chord = length(point - previous);
        if (chord < 2.015f * mm || chord > 7.5f * mm || crosses_cavity(a, previous, point) ||
            open_barrier_crossed(a, previous, point) ||
            !explicit_head_clear(a, point, o.root_radius_mm * mm) ||
            !explicit_head_clear(a, mix(previous, point, .5f), o.root_radius_mm * mm))
            break;
        if (points.size() > 1 &&
            dot(unit(previous - points[points.size() - 2].sample.position), unit(point - previous)) < .79f)
            break;
        points.push_back({{point, normal, seat->wall.ref}, o.root_radius_mm * mm, .50f, 0.f});
        direction = unit(tangent(direction, normal));
        root = target;
    }
    if (points.size() < 6)
        return false;
    for (std::size_t j = 1; j < points.size(); ++j) {
        const float u = float(j) / float(points.size() - 1);
        points[j].radius = std::lerp(o.root_radius_mm, o.tip_radius_mm, u * u) * mm;
    }
    return true;
}

// Grow an inner layer from the scalp in the measured direction of the canopy.
// Roof and lining rays bound the available depth independently at each step.
// The chart is used here as a guide for this short layer; other shafts still
// follow the source hair exterior and can leave the selected root region.
float authored_loft_room(const SourceAnalysis &a, Vec3f scalp, const FollicleSeat &roof, float radius) {
    const float mm = a.frame.canonical_mm(1.f);
    const float eps = .08f * mm;
    float ceiling = roof.thickness;
    if (ceiling > eps) {
        const auto liner = ray_cast(a.mesh, a.cavity_barrier_bvh, scalp + roof.axis * eps, roof.axis, ceiling - eps);
        if (liner)
            ceiling = std::min(ceiling, liner->distance + eps);
    }
    return ceiling - std::max(2.f * radius, .55f * mm);
}

bool grow_authored_loft(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o,
                        const UndercoatMatch &match, float phase, RootedFiber &fiber) {
    const float mm = a.frame.canonical_mm(1.f);
    const float spacing = std::lerp(3.1f, 4.4f, phase) * mm;
    const float radius = o.root_radius_mm * mm;
    const float launch_lift = std::max(a.frame.scene_mm(2.6f), 1.85f * radius);
    auto pin = match.pin;
    auto root = scalp_pin_position(a.scalp, pin);
    if (authored_loft_room(a, root, match.seat, radius) < launch_lift)
        return false;
    auto normal = scalp_normal(a, pin);
    const auto drift = scalp_flow(a, root, normal);
    auto flow = unit(tangent(f.flow[match.seat.wall.ref.face].tangent_axis, normal));
    if (dot(flow, drift) < 0.f)
        flow = flow * -1.f;
    auto direction = unit(mix(drift, flow, .55f) + cross(normal, drift) * ((phase - .5f) * .34f));
    if (length(direction) < .5f)
        return false;

    auto &points = fiber.points;
    points.clear();
    points.push_back({{root, normal, match.seat.wall.ref}, radius, .50f, 0.f});
    fiber.gather = 2;
    const auto component = a.faces[match.seat.wall.ref.face].component;
    const unsigned steps = unsigned(std::lerp(10.f, 17.f, phase));
    float height = 0.f;
    for (unsigned j = 1; j <= steps; ++j) {
        const auto next = region_pin(a, root + direction * spacing, spacing, {}, &pin);
        if (!next)
            break;
        const auto target = scalp_pin_position(a.scalp, *next);
        const auto next_normal = scalp_normal(a, *next);
        if (dot(target - root, direction) < .65f * spacing || aperture_zone(a, target) ||
            crosses_part(a, root, target))
            break;
        const auto roof = authored_roof(a, target, next_normal);
        if (!roof || (a.faces[roof->wall.ref.face].component != component &&
                      dot(roof->wall.normal, match.seat.wall.normal) < .55f))
            break;
        // Measure the roof and lining on the same axis used to lift the
        // strand. Roof depth alone would place it through a cavity liner.
        const auto axis = roof->axis;
        const float room = authored_loft_room(a, target, *roof, radius);
        if (room < launch_lift)
            break;
        const float loft = std::min(room * std::lerp(.28f, .64f, phase), 6.f * spacing);
        const float desired = std::lerp(launch_lift, std::max(launch_lift, loft), smooth(float(j - 1) / 8.f));
        const float next_height = std::min(room, std::clamp(desired, height - .38f * spacing, height + launch_lift));
        const auto point = target + axis * next_height;
        const auto previous = points.back().sample.position;
        const float chord = length(point - previous);
        if (chord < 2.015f * mm || chord > 2.1f * spacing || !supported_front_launch(a, previous, point) ||
            crosses_cavity(a, previous, point) ||
            open_barrier_crossed(a, previous, point) ||
            (a.explicit_head && (!explicit_head_clear(a, point, radius) ||
                (j > 1 && !explicit_head_clear(a, mix(previous, point, .5f), radius)))))
            break;
        if (j > 1 && dot(unit(previous - points[points.size() - 2].sample.position), unit(point - previous)) < .78f)
            break;
        points.push_back({{point, next_normal, roof->wall.ref}, radius, .50f, 0.f});
        auto local_flow = unit(tangent(f.flow[roof->wall.ref.face].tangent_axis, next_normal));
        if (dot(local_flow, direction) < 0.f)
            local_flow = local_flow * -1.f;
        direction = unit(mix(tangent(direction, next_normal), local_flow, .20f));
        if (length(direction) < .5f)
            break;
        height = next_height;
        root = target;
        pin = *next;
    }
    if (points.size() < 6)
        return false;
    for (std::size_t j = 1; j < points.size(); ++j) {
        const float u = float(j) / float(points.size() - 1);
        points[j].radius = std::lerp(o.root_radius_mm, o.tip_radius_mm, u * u) * mm;
    }
    return true;
}

// Sample scalp area, order candidates by measured canopy coverage, then match
// the best spaced follicles to that footprint. The sample stream and the tie
// order are independent of the worker count.
using CoverageCounts = std::unordered_map<CoverageCell, unsigned, CoverageCellHash>;

ComponentId coverage_island(const SourceAnalysis &a, const ScalpPin &pin) {
    return a.scalp.is_explicit ? a.scalp.face_binding[pin.triangle].island : invalid_id;
}

unsigned local_density(const CoverageCounts &counts, CoverageCell key, unsigned center_weight = 1) {
    unsigned density = 0;
    const auto cell = key.cell;
    for (int z = -1; z <= 1; ++z)
        for (int y = -1; y <= 1; ++y)
            for (int x = -1; x <= 1; ++x) {
                key.cell = {cell.x + x, cell.y + y, cell.z + z};
                if (const auto found = counts.find(key); found != counts.end())
                    density += found->second * (x || y || z ? 1u : center_weight);
            }
    return density;
}

std::vector<UndercoatMatch> undercoat_matches(const SourceAnalysis &a, const FlowAndFeatures &f,
                                             const SolveOptions &o, GpuSurfaceAccel *gpu,
                                             const CoverageCounts &canopy,
                                             const CoverageCounts &head_coverage,
                                             const CoverageCounts &root_coverage,
                                             float coverage_pitch) {
    const auto &scalp = a.scalp;
    std::vector<double> area;
    area.reserve(scalp.mesh.triangles.size());
    double total = 0.;
    for (const auto &tri : scalp.mesh.triangles) {
        const auto x = scalp.mesh.vertices[tri[0]], y = scalp.mesh.vertices[tri[1]], z = scalp.mesh.vertices[tri[2]];
        total += length(cross(y - x, z - x));
        area.push_back(total);
    }
    const auto count = std::min(80000u, o.render_budget() * 2u);
    std::vector<std::optional<UndercoatMatch>> slots(count);
    const float r = a.cranial.skull_radius;
    const float mm = a.frame.canonical_mm(1);
    const float authored_loft_min_depth = a.frame.scene_mm(authored_loft_min_scene_mm);
    const bool gpu_undercoat = gpu && !scalp.is_explicit && !a.explicit_head;
    std::vector<std::int32_t> gpu_initial_slot(count, -1);
    std::vector<GpuUndercoatQuery> gpu_initial_queries;
    gpu_initial_queries.reserve(count);
    std::vector<GpuUndercoatResult> gpu_initial_results;
    bool gpu_initial_ready = false;
    if (gpu_undercoat) {
        const float inset = .12f * mm;
        for (std::size_t i = 0; i < count; ++i) {
            const auto seed = hash32(o.seed ^ (std::uint32_t(i) + 0xb8e6a951u));
            const auto face = std::min<std::size_t>(scalp.mesh.triangles.size() - 1,
                std::size_t(std::lower_bound(area.begin(), area.end(), total * (i + random01(seed)) / count) - area.begin()));
            const float t = std::sqrt(random01(seed + 1)), u = random01(seed + 2);
            const Vec3f w{1.f - t, t * u, t * (1.f - u)};
            const Vec3f root = scalp_pin_position(scalp, {ScalpFaceId(face), w, {}});
            const Vec3f qhead = root - a.cranial.head_center;
            if (qhead.z < -.24f * r || aperture_zone(a, root))
                continue;
            const Vec3f axis = unit(qhead);
            const Vec3f origin = root - axis * inset;
            gpu_initial_slot[i] = static_cast<std::int32_t>(gpu_initial_queries.size());
            gpu_initial_queries.emplace_back();
            auto &q = gpu_initial_queries.back();
            q.origin_x = origin.x; q.origin_y = origin.y; q.origin_z = origin.z; q.tmax = .43f * r;
            q.dir_x = axis.x; q.dir_y = axis.y; q.dir_z = axis.z;
            q.root_x = root.x; q.root_y = root.y; q.root_z = root.z;
        }
        gpu_initial_ready = gpu->undercoat_follicle_batch(gpu_initial_queries, gpu_initial_results);
    }
    parallel_ranges(count, o.thread_count, 256, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto seed = hash32(o.seed ^ (std::uint32_t(i) + 0xb8e6a951u));
            const auto face = std::min<std::size_t>(scalp.mesh.triangles.size() - 1,
                std::size_t(std::lower_bound(area.begin(), area.end(), total * (i + random01(seed)) / count) - area.begin()));
            const float t = std::sqrt(random01(seed + 1)), u = random01(seed + 2);
            const auto tri = scalp.mesh.triangles[face];
            const Vec3f w{1.f - t, t * u, t * (1.f - u)};
            const auto v0 = scalp.vertex_uv[tri[0]], v1 = scalp.vertex_uv[tri[1]], v2 = scalp.vertex_uv[tri[2]];
            ScalpPin pin{ScalpFaceId(face), w, {v0.x*w.x + v1.x*w.y + v2.x*w.z, v0.y*w.x + v1.y*w.y + v2.y*w.z}};
            if (scalp.is_explicit) {
                const auto sampled = scalp_pin_position(scalp, pin);
                const auto checked = region_pin(a, sampled, a.frame.scene_mm(.10f), {}, &pin);
                if (!checked)
                    continue;
                pin = *checked;
            }
            const auto root = scalp_pin_position(scalp, pin);
            const auto q = root - a.cranial.head_center;
            if (q.z < -.24f * r || aperture_zone(a, root))
                continue;
            if (scalp.is_explicit) {
                const auto roof = authored_roof(a, root, scalp_normal(a, pin));
                if (!roof)
                    continue;
                if (roof->thickness > authored_loft_min_depth) {
                    const auto component = a.faces[roof->wall.ref.face].component;
                    const auto roots = local_density(root_coverage,
                        {cell_at(root, 1.f / coverage_pitch), component, coverage_island(a, pin)});
                    const float priority = 1.f / std::sqrt(1.f + float(roots));
                    slots[i] = UndercoatMatch{pin, *roof, seed, priority, roots == 0, false, false, true};
                    continue;
                }
            }
            std::optional<FollicleSeat> seat;
            const auto slot = gpu_initial_slot[i];
            const auto *result = gpu_initial_ready && slot >= 0 ? &gpu_initial_results[std::size_t(slot)] : nullptr;
            if (!result || (result->packed & gpu_replay_mask) != 0u) {
                seat = follicle_seat(a, root);
            } else if ((result->packed & 3u) == 1u && dot(Vec3f{result->nx, result->ny, result->nz}, unit(q)) >= .18f) {
                seat = FollicleSeat{undercoat_gpu_hit(*result), unit(q), std::max(0.f, result->distance - .12f * mm)};
            }
            const auto deep = head_bed_seat(a, root);
            const bool head_bed = deep && (deep->thickness > .28f * r ||
                (q.z > .50f * r && !on_part(a, root)));
            if (head_bed)
                seat = deep;
            else if (seat)
                *seat = visible_seat(a, root, *seat);
            if (!seat || seat->thickness < .25f * mm)
                continue;
            const auto component = a.faces[seat->wall.ref.face].component;
            const auto density = local_density(canopy, {cell_at(seat->wall.position, 1.f / coverage_pitch), component}, 3);
            const float rear = smooth((-q.x / r - .43f) / .40f) * smooth(1.f - std::abs(q.y) / (.65f * r));
            const float crown = smooth((q.z / r - .40f) / .42f);
            const float thin = seat->thickness < 4.2f * mm ? .24f : 0.f;
            if (!head_bed && rear + crown + thin <= .03f)
                continue;
            const float part_relief = (a.parting.split() && q.z > .55f * r) ?
                smooth(1.f - std::abs(a.parting.distance(seat->wall.position)) / (.23f * r)) : 0.f;
            const bool sparse = density < 4;
            float priority = (rear * 1.28f + crown * .48f + part_relief * .32f + thin) / std::sqrt(1.f + density);
            if (head_bed) {
                const auto shafts = local_density(head_coverage, {cell_at(seat->axis * r, 1.f / coverage_pitch), component});
                priority = (1.f + .6f * smooth((seat->thickness / r - .38f) / .25f)) /
                    std::sqrt(1.f + .12f * shafts);
            }
            slots[i] = UndercoatMatch{pin, *seat, seed, priority, sparse, false, head_bed};
        }
    });
    std::vector<UndercoatMatch> matches;
    matches.reserve(count);
    for (auto &slot : slots)
        if (slot)
            matches.push_back(*slot);
    const auto &samples = a.exterior_cloud.samples;
    std::vector<std::optional<UndercoatMatch>> measured(samples.size());
    parallel_ranges(samples.size(), o.thread_count, 256, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto &sample = samples[i];
            const auto q = sample.position - a.cranial.head_center;
            const float part_dist = a.parting.split() ? std::abs(a.parting.distance(sample.position)) : std::abs(q.y);
            // Keep the ordinary cap sampler conservative, but do not drop a
            // measured face at a real domain seam. Bun gather walls and the
            // upper temporal wedge are exactly where radial/parting filters
            // otherwise leave an open surface strip between diverging locks.
            const bool bun_seam = f.has_updo_bun && q.x > .25f * r && q.x < .72f * r && q.z > .35f * r;
            const bool temporal_seam = !f.has_updo_bun && q.x > .10f * r &&
                q.x < .50f * r && q.z > .40f * r && q.z < .95f * r &&
                part_dist > .45f * r && std::abs(q.y) < .98f * r;
            const bool seam = bun_seam || temporal_seam;
            if ((!seam && (q.z < .66f * r || q.z > 1.38f * r || part_dist > .38f * r)) ||
                (seam && (q.z > 1.38f * r || std::hypot(q.x, q.y) > 1.05f * r)) ||
                dot(sample.normal, unit(q)) < .43f || (!seam && aperture_zone(a, sample.position))) {
                continue;
            }
            const auto component = a.faces[sample.ref.face].component;
            const auto density = local_density(canopy, {cell_at(sample.position, 1.f / coverage_pitch), component}, 3);
            const auto pin = region_pin(a, sample.position, .30f * r, sample.normal);
            if (!pin)
                continue;
            const auto root = scalp_pin_position(scalp, *pin);
            const auto thickness = length(sample.position - root);
            const bool valid_thickness = thickness >= 2.2f * mm &&
                (seam ? thickness <= .24f * r : thickness <= 16.f * mm);
            if (!valid_thickness || (!seam && !covered_follicle(a, root)) ||
                crosses_cavity(a, root, sample.position))
                continue;
            const auto radial = unit(root - a.cranial.head_center);
            const auto direct = follicle_seat(a, root);
            bool junction_seed = false;
            if (direct && length(direct->wall.position - sample.position) < 5.5f * mm) {
                // A radial footprint can hit the neighboring lock at a domain
                // junction. Treat that disagreement as a seam witness rather
                // than declaring the surface covered: the neighboring wall
                // leaves the actual boundary without a rooted transition.
                const auto direct_component = a.faces[direct->wall.ref.face].component;
                junction_seed = direct_component != component || dot(direct->wall.normal, sample.normal) < .72f;
                if (!junction_seed && !seam)
                    continue; // The ordinary footprint sampler already sees this wall.
            }
            const auto seed = hash32(o.seed ^ (std::uint32_t(i) + 0xc815de37u));
            const SurfaceHit wall{sample.ref, sample.position, sample.normal, thickness};
            const float seam_bonus = seam ? 20.0f : 0.f;
            const float priority = ((.95f - .53f * std::clamp(part_dist / (.40f * r), 0.f, 1.f)) +
                                    seam_bonus + (junction_seed ? .62f : 0.f)) / std::sqrt(2.f + density);
            // A measured seam witness must be allowed to use the conformal
            // route when its oblique recessed-bed shortcut is too long; the
            // old surface_seed-only path silently discarded those witnesses.
            measured[i] = UndercoatMatch{*pin, {wall, radial, thickness}, seed, priority,
                                         true, true, false, false, seam};
        }
    });
    // A narrow recess can fall between the globally spaced source samples.
    // Refine each underrepresented wall tile in its own tangent plane, then
    // project back to the same sheet and verify the new follicle column.
    std::unordered_map<ComponentId, FollicleGrid> wall_tiles, seam_wall_tiles;
    // Tile selection is greedy. Refine the selected tiles independently,
    // then interleave their hits with the original witnesses before sorting.
    struct Tile {
        const UndercoatMatch *source;
        std::vector<UndercoatMatch> hits;
    };
    std::vector<Tile> tiles_to_refine;
    for (const auto &candidate : measured) {
        if (!candidate)
            continue;
        const auto &match = *candidate;
        const auto &wall = match.seat.wall;
        if (match.priority < .21f)
            continue;
        const auto component = a.faces[wall.ref.face].component;
        auto &tile_map = match.seam ? seam_wall_tiles : wall_tiles;
        auto &tiles = tile_map.try_emplace(component, match.seam ? 1.05f * mm : 2.2f * mm).first->second;
        if (!tiles.clear(wall.position, match.seam ? 1.0f * mm : 1.9f * mm))
            continue;
        tiles.add(wall.position);
        tiles_to_refine.push_back({&match, {}});
    }
    const auto refine_tile = [&](Tile &tile) {
        const auto &match = *tile.source;
        const auto &wall = match.seat.wall;
        const auto component = a.faces[wall.ref.face].component;
        const SurfaceFilter filter{wall.normal, .65f, component};
        const auto u = unit(cross(wall.normal, Vec3f{0.f, 1.f, 0.f}));
        const auto v = unit(cross(wall.normal, u));
        const unsigned probes = match.seam && !f.has_updo_bun ? 96u : 18u;
        const float probe_radius = match.seam && !f.has_updo_bun ? 7.5f * mm : 3.8f * mm;
        for (unsigned j = 0; j < probes; ++j) {
            const auto seed = hash32(match.id ^ (0x36fb9a61u + j));
            const float turn = (float(j) + random01(seed) * .65f) * 2.3999632f;
            const float spread = std::sqrt((float(j) + .5f) / float(probes)) * probe_radius;
            const auto probe = wall.position + (u * std::cos(turn) + v * std::sin(turn)) * spread;
            auto hit = nearest_exterior(a, probe, 1.6f * mm, filter);
            if (!hit || crosses_cavity(a, wall.position, hit->position) || crosses_part(a, wall.position, hit->position))
                continue;
            const auto pin = region_pin(a, hit->position, .22f * r, hit->normal);
            if (!pin)
                continue;
            const auto root = scalp_pin_position(scalp, *pin);
            const auto thickness = length(hit->position - root);
            if (thickness < 2.7f * mm || thickness > 16.f * mm || !covered_follicle(a, root) ||
                !scalp_approach_supported(a, root, hit->position) || crosses_cavity(a, root, hit->position))
                continue;
            const auto axis = unit(root - a.cranial.head_center);
            tile.hits.push_back({*pin, {*hit, axis, thickness}, seed, match.priority * .98f,
                                 true, true, false, false, match.seam});
        }
    };
    parallel_ranges(tiles_to_refine.size(), o.thread_count, 4, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i)
            refine_tile(tiles_to_refine[i]);
    });
    auto tile = tiles_to_refine.begin();
    for (const auto &candidate : measured) {
        if (!candidate)
            continue;
        matches.push_back(*candidate);
        if (tile != tiles_to_refine.end() && tile->source == &*candidate) {
            matches.insert(matches.end(), tile->hits.begin(), tile->hits.end());
            ++tile;
        }
    }
    std::stable_sort(matches.begin(), matches.end(), [](const auto &x, const auto &y) { return x.priority > y.priority; });
    return matches;
}
} // namespace

namespace {
using RootClock = std::chrono::steady_clock;
struct RootDiagnostics {
    std::uint32_t footprint_ray_misses{}, thin_tier_regrowth_failures{}, head_bed_curves{};
    std::uint32_t authored_loft_curves{}, authored_loft_guides{}, guides_before_clearance{};
    std::uint32_t authored_shell_curves{}, authored_shell_guides{};
    double streams_ms{}, footprint_ms{}, refill_ms{};
};
thread_local RootDiagnostics root_diagnostics;

double root_elapsed(RootClock::time_point start) {
    return std::chrono::duration<double, std::milli>(RootClock::now() - start).count();
}
} // namespace

void append_root_stats(std::ostream &json, const SourceAnalysis &a) {
    if (!a.strips.empty())
        json << ",\"hair_card_strips\":" << a.strips.size() << ",\"alpha_card_strips\":"
             << std::count_if(a.strips.begin(), a.strips.end(), [](const auto &strip) { return strip.mask; });
    json << ",\"footprint_ray_miss_rejections\":" << root_diagnostics.footprint_ray_misses
         << ",\"thin_tier_regrowth_rejections\":" << root_diagnostics.thin_tier_regrowth_failures
         << ",\"root_streams_ms\":" << root_diagnostics.streams_ms
         << ",\"root_footprint_ms\":" << root_diagnostics.footprint_ms
         << ",\"root_refill_ms\":" << root_diagnostics.refill_ms;
    if (a.explicit_head)
        json << ",\"head_bed_curves\":" << root_diagnostics.head_bed_curves;
    if (a.scalp.is_explicit)
        json << ",\"explicit_scalp_loft_curves_before_clearance\":" << root_diagnostics.authored_loft_curves
             << ",\"explicit_scalp_loft_guides_before_clearance\":" << root_diagnostics.authored_loft_guides
             << ",\"explicit_scalp_guides_before_clearance\":" << root_diagnostics.guides_before_clearance
             << ",\"explicit_scalp_shell_curves_before_clearance\":" << root_diagnostics.authored_shell_curves
             << ",\"explicit_scalp_shell_guides_before_clearance\":" << root_diagnostics.authored_shell_guides;
}

std::optional<SurfaceHit> card_follicle_footprint(const SourceAnalysis &a, Vec3f scalp_point) {
    return follicle_footprint(a, scalp_point);
}

namespace {
struct Batch {
    std::vector<DraftCurve> curves;
    std::vector<DraftPoint> points;
};

// A transplant can change the number and spacing of controls, and a donor
// may already have a follicle, shoulder and feathered tip. Transfer only the
// recipient's unbound profile, matching gather..tip to the whole input arc.
void restore_exterior_profile(std::span<const DraftPoint> input, RootedFiber &fiber) {
    auto path = std::span(fiber.points);
    const auto arc_length = [](std::span<const DraftPoint> points) {
        float total = 0.f;
        for (std::size_t j = 1; j < points.size(); ++j)
            total += length(points[j].sample.position - points[j - 1].sample.position);
        return total;
    };
    const auto exterior = path.subspan(fiber.gather);
    const float source_length = arc_length(input), target_length = arc_length(exterior);
    for (auto &p : path.first(fiber.gather + 1)) {
        p.radius = input.front().radius;
        p.volume_depth = input.front().volume_depth;
    }
    float distance = 0.f, lo = 0.f, hi = 0.f;
    std::size_t right = 0;
    for (std::size_t j = 1; j + 1 < exterior.size(); ++j) {
        distance += length(exterior[j].sample.position - exterior[j - 1].sample.position);
        const float u = target_length > 0.f ? distance / target_length : float(j) / float(exterior.size() - 1);
        const float at = u * source_length;
        while (right + 1 < input.size() && hi <= at) {
            lo = hi;
            ++right;
            hi += length(input[right].sample.position - input[right - 1].sample.position);
        }
        const auto &a = input[right ? right - 1 : 0], &b = input[right];
        const float t = hi > lo ? std::clamp((at - lo) / (hi - lo), 0.f, 1.f) : 1.f;
        exterior[j].radius = std::lerp(a.radius, b.radius, t);
        exterior[j].volume_depth = std::lerp(a.volume_depth, b.volume_depth, t);
    }
    exterior.back().radius = input.back().radius;
    exterior.back().volume_depth = input.back().volume_depth;
}

// A scalar per bank rather than an average of signed exterior tangents. A
// concentrated exit of long rails is a sink; a loose sheet descends away
// from its part. Never diffuse through the seam or across disconnected skin.
FlowBasin launch_field(const SourceAnalysis &a, const FlowAndFeatures &f, const GroomDraft &d) {
    const auto &skin = a.scalp.mesh;
    const auto h = a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    struct Sink {
        Vec3f sum;
        float square{};
        unsigned count{};
    };
    std::array<Sink, 2> ends{};
    for (const auto &c : std::span(d.curves).first(d.guide_curve_count)) {
        if (!c.points.count || c.stem_routed)
            continue;
        const auto path = std::span(d.points).subspan(c.points.first, c.points.count);
        const auto tip = path.back().sample.position - h;
        if (tip.z > -1.65f * r || std::abs(tip.y) < .45f * r)
            continue;
        // Last near-cranial witness before the hanging section, not its curl.
        for (auto it = path.rbegin(); it != path.rend(); ++it) {
            const auto q = it->sample.position - h;
            if (q.z < -.18f * r || length(q) > 1.55f * r || q.y * tip.y <= 0.f)
                continue;
            auto &end = ends[tip.y > 0.f];
            end.sum = end.sum + q;
            end.square += dot(q, q);
            ++end.count;
            break;
        }
    }
    for (auto &end : ends) {
        end.sum = end.sum * (1.f / std::max(1u, end.count));
        if (end.count < 12 || end.square / end.count - dot(end.sum, end.sum) > .19f * r * r)
            end.count = 0;
    }
    const auto potential = [&](Vec3f p, bool positive) {
        const auto q = p - h;
        const auto &end = ends[positive];
        const float bank = (positive ? 1.f : -1.f) * a.parting.distance(p);
        if (end.count)
            return .18f * bank - length(q - end.sum);
        if (f.has_updo_bun)
            return .30f * bank - length(p - f.updo_gather);
        return bank - .25f * q.x - .65f * q.z;
    };
    FlowBasin field;
    field.gradient.resize(skin.vertices.size());
    for (const auto &t : skin.triangles) {
        const auto p = skin.vertices[t[0]], q = skin.vertices[t[1]], v = skin.vertices[t[2]];
        const auto normal = unit(cross(q - p, v - p));
        // Area-weighted finite-element gradient. Evaluate both one-sided
        // extensions on a triangle straddling the valley.
        for (const auto k : t) {
            const bool side = a.parting.distance(skin.vertices[k]) >= 0.f;
            const float base = potential(p, side);
            field.gradient[k] = field.gradient[k] + cross(v - p, normal) * (potential(q, side) - base) +
                                cross(normal, q - p) * (potential(v, side) - base);
        }
    }
    return field;
}

std::vector<float> plan_launches(const SourceAnalysis &a, const FlowAndFeatures &f, const GroomDraft &d,
                                 const std::vector<std::vector<std::size_t>> &lanes,
                                 std::vector<MasterStream> &streams) {
    std::vector<float> offsets;
    if (a.scalp.is_explicit)
        return offsets;
    offsets.resize(d.curves.size());
    const auto field = launch_field(a, f, d);
    const float mm = a.frame.canonical_mm(1.f), r = a.cranial.skull_radius;
    FollicleGrid assigned(.75f * mm, d.scalp_routes.size());
    RailFamily family;
    auto &order = family.order;
    for (std::size_t i = 0; i < d.scalp_routes.size(); ++i) {
        const auto &members = lanes[i];
        if (members.empty())
            continue;
        const auto &row = d.curves[members.front()];
        if (row.points.count < 2 || row.stem_routed || row.updo_region == MTG_UPDO_COIL ||
            (row.braid_bundle >= 0 && f.relief_lobe(row.source_component)))
            continue;
        const auto path = std::span(d.points).subspan(row.points.first, row.points.count);
        const auto &front = path.front().sample;
        auto landing = local_scalp_pin(a, front, inset_core(a, front));
        if (!landing && d.scalp_routes[i].pin.triangle >= 0)
            landing = d.scalp_routes[i].pin;
        if (!landing)
            continue;
        const auto p = scalp_pin_position(a.scalp, *landing), n = scalp_normal(a, *landing);
        const auto slope = field.direction(a, *landing);
        const auto arm = path[std::min<std::size_t>(4, path.size() - 1)].sample.position - front.position;
        const auto measured = unit(tangent(arm, n));
        auto &plan = family.launch;
        plan = {};
        plan.forward = unit(mix(slope, measured, dot(slope, measured) > .15f ? .42f : .16f));
        plan.transverse = unit(cross(n, plan.forward));
        // Reserve an upstream site in a deterministic order before workers
        // can race for it. A proposal is never itself a coverage certificate.
        const float lead = std::clamp(.65f * length(front.position - p) + .09f * r, .09f * r, .22f * r);
        for (const float t : {1.f, .76f, 1.24f, .46f}) {
            const auto seed = p - plan.forward * (lead * t);
            const auto seat = region_pin(a, seed, .10f * r, {}, &*landing);
            if (!seat)
                continue;
            const auto root = scalp_pin_position(a.scalp, *seat);
            if (crosses_part(a, root, p) || !assigned.clear(root, .75f * mm) || !follicle_footprint(a, root))
                continue;
            assigned.add(root);
            plan.seat = *seat;
            break;
        }
        streams[i].launch = plan;
        order.clear();
        for (const auto k : members) {
            const auto &c = d.curves[k];
            const auto x = d.points[c.points.first + std::min(2u, c.points.count - 1)].sample.position;
            order.emplace_back(dot(x - p, plan.transverse), k);
        }
        std::sort(order.begin(), order.end());
        const float spacing = std::min(.62f * mm, .08f * r / float(order.size()));
        for (std::size_t k = 0; k < order.size(); ++k)
            offsets[order[k].second] = (float(k) - .5f * float(order.size() - 1)) * spacing;
    }
    return offsets;
}

void fit_root_masters(const SourceAnalysis &a, const FlowAndFeatures &f, const GeodesicField &g,
                      const SolveOptions &o, const GroomDraft &d, const ExteriorLaneLimits &limits,
                      std::size_t bridge_offset, const std::vector<std::vector<std::size_t>> &lanes,
                      std::vector<MasterStream> &streams) {
    const std::size_t n_streams = streams.size();
    const bool prof = []() { const char *v = std::getenv("MTG_GPU_VERBOSE"); return v && v[0] == '1'; }();
    const auto fit_t0 = prof ? RootClock::now() : RootClock::time_point{};

    // Pass 1: try the primary candidate c0 on its existing d.scalp_routes[i] in parallel.
    // Streams that succeed never need a shallow fallback scalp_route().
    std::vector<std::uint8_t> done(n_streams, 0u);
    std::vector<std::uint8_t> c0_state(n_streams, 0u); // 0=not_tried, 1=rep_failed, 2=r1_failed_have_ext
    std::vector<std::vector<DraftPoint>> c0_ext(n_streams);
    parallel_ranges(n_streams, o.thread_count, 16, [&](std::size_t first, std::size_t last) {
        std::vector<DraftPoint> exterior;
        for (auto i = first; i < last; ++i) {
            if (lanes[i].empty()) {
                done[i] = 1u;
                continue;
            }
            if (i >= bridge_offset)
                continue;
            auto &stream = streams[i];
            const auto index = lanes[i][0];
            const auto &candidate = d.curves[index];
            const auto input = std::span(d.points).subspan(candidate.points.first, candidate.points.count);
            const auto profile = fiber_profile(a, f, candidate, input);
            stream.routed_channel.reset();
            if (!repair_stream(a, input, candidate, limits, profile, exterior)) {
                c0_state[i] = 1u;
                continue;
            }
            auto pin = root_on_route(a, d.scalp_routes[i], exterior, candidate, profile, stream.fiber, stream.launch);
            if (pin) {
                compact_fiber(a, o, profile, stream.fiber);
                stream.curve = candidate;
                stream.curve.kind = CurveKind::macro_guide;
                stream.curve.pin = *pin;
                stream.curve.scalp_gather_end = stream.fiber.gather;
                stream.curve.authored_shell_entry = stream.fiber.authored_shell_entry;
                stream.exterior = std::move(exterior);
                bind_fiber(a, o, stream.curve, stream.fiber, gather_fraction(stream.fiber));
                done[i] = 1u;
            } else {
                c0_state[i] = 2u;
                c0_ext[i] = std::move(exterior);
            }
        }
    });
    const double pass1_ms = prof ? root_elapsed(fit_t0) : 0.0;
    const auto cache_t0 = prof ? RootClock::now() : RootClock::time_point{};

    // Collect unresolved stream indices & deterministic Tree-DP scalp_route cache requests.
    std::vector<std::size_t> pending_streams;
    pending_streams.reserve(n_streams);
    std::vector<std::pair<FaceId, std::uint8_t>> sr_requests;
    sr_requests.reserve(n_streams * 2);
    for (std::size_t i = 0; i < n_streams; ++i) {
        if (done[i])
            continue;
        pending_streams.push_back(i);
        const bool is_bridge = i >= bridge_offset;
        for (std::size_t pos = 0; pos < lanes[i].size(); ++pos) {
            if (pos == 0 && c0_state[i] == 1u)
                continue;
            const auto index = lanes[i][pos];
            const auto &candidate = d.curves[index];
            if (is_bridge && candidate.pin.triangle >= 0)
                continue;
            const auto input = std::span(d.points).subspan(candidate.points.first, candidate.points.count);
            const auto profile = fiber_profile(a, f, candidate, input);
            const FaceId face = (pos == 0 && c0_state[i] == 2u && !c0_ext[i].empty())
                ? c0_ext[i].front().sample.support.face
                : (!input.empty() ? input.front().sample.support.face : -1);
            if (face >= 0) {
                const std::uint8_t mode = static_cast<std::uint8_t>((profile.stem ? 2u : 0u) | (is_bridge ? 0u : 1u));
                sr_requests.emplace_back(face, mode);
            }
        }
    }

    ScalpRouteTreeCache sr_cache;
    sr_cache.build(a, g, o, sr_requests);
    const double cache_ms = prof ? root_elapsed(cache_t0) : 0.0;
    const auto pass2_t0 = prof ? RootClock::now() : RootClock::time_point{};

    // A long lane can exhaust every fallback. Schedule those streams first
    // without reordering candidates within a lane or the output slots.
    if (o.thread_count != 1)
        std::stable_sort(pending_streams.begin(), pending_streams.end(), [&](auto x, auto y) {
            return lanes[x].size() > lanes[y].size();
        });
    parallel_ranges(pending_streams.size(), o.thread_count, 1, [&](std::size_t first, std::size_t last) {
        thread_local std::vector<DraftPoint> exterior;
        for (auto pi = first; pi < last; ++pi) {
            const auto i = pending_streams[pi];
            auto &stream = streams[i];
            for (std::size_t pos = 0; pos < lanes[i].size(); ++pos) {
                if (pos == 0 && c0_state[i] == 1u)
                    continue;
                const auto index = lanes[i][pos];
                const auto &candidate = d.curves[index];
                const auto input = std::span(d.points).subspan(candidate.points.first, candidate.points.count);
                const auto profile = fiber_profile(a, f, candidate, input);
                stream.routed_channel.reset();

                std::optional<ScalpPin> pin;
                if (pos == 0 && c0_state[i] == 2u) {
                    exterior = std::move(c0_ext[i]);
                } else {
                    if (!repair_stream(a, input, candidate, limits, profile, exterior))
                        continue;
                    ScalpRoute fallback;
                    if (i >= bridge_offset && candidate.pin.triangle < 0)
                        fallback = sr_cache.query(a, g, exterior.front().sample, profile.stem, false);
                    const auto &route = i < bridge_offset ? d.scalp_routes[i] : fallback;
                    pin = root_on_route(a, route, exterior, candidate, profile, stream.fiber, stream.launch);
                    if (pin)
                        compact_fiber(a, o, profile, stream.fiber);
                }
                if (!pin && i < bridge_offset) {
                    auto fallback = sr_cache.query(a, g, exterior.front().sample, profile.stem, true);
                    pin = root_on_route(a, fallback, exterior, candidate, profile, stream.fiber, stream.launch);
                    if (pin)
                        compact_fiber(a, o, profile, stream.fiber);
                    if (pin)
                        stream.routed_channel = std::move(fallback);
                }
                if (!pin)
                    continue;
                stream.curve = candidate;
                stream.curve.kind = CurveKind::macro_guide;
                stream.curve.pin = *pin;
                stream.curve.scalp_gather_end = stream.fiber.gather;
                stream.curve.authored_shell_entry = stream.fiber.authored_shell_entry;
                stream.exterior = std::move(exterior);
                bind_fiber(a, o, stream.curve, stream.fiber, gather_fraction(stream.fiber));
                break;
            }
        }
    });
    const double pass2_ms = prof ? root_elapsed(pass2_t0) : 0.0;
    const auto graft_t0 = prof ? RootClock::now() : RootClock::time_point{};
    graft_distal_streams(a, f, o, d, limits, lanes, streams);
    const double graft_ms = prof ? root_elapsed(graft_t0) : 0.0;
    if (prof) {
        std::fprintf(stderr, "[MTG-GPU] fit_root_masters breakdown: pass1=%.1fms sr_cache.build=%.1fms pass2=%.1fms graft_distal_streams=%.1fms\n",
                     pass1_ms, cache_ms, pass2_ms, graft_ms);
        std::fflush(stderr);
    }
    // Finish grafts before arena compaction and compute the shared launch
    // once per live stream. Only the offset varies across its render curves.
    parallel_ranges(streams.size(), o.thread_count, 64, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            auto &stream = streams[i];
            if (stream.exterior.empty())
                continue;
            if (stream.grafted) {
                const auto span = stream.curve.points;
                restore_exterior_profile(std::span(d.points).subspan(span.first, span.count), stream.fiber);
                bind_fiber(a, o, stream.curve, stream.fiber, gather_fraction(stream.fiber));
            } else if (length(stream.launch.forward) > .5f) {
                auto &plan = stream.launch;
                plan.seat = stream.curve.pin;
                const auto along = stream.fiber.points[1].sample.position - stream.fiber.points[0].sample.position;
                const auto normal = scalp_normal(a, plan.seat);
                plan.forward = unit(plan.forward + unit(tangent(along, normal)) * .65f);
            }
        }
    });
}

template <class StreamIndex>
void compact_exterior_candidates(GroomDraft &draft, const std::vector<MasterStream> &streams,
                                 const StreamIndex &stream_of) {
    // Masters already own their spans. Render fitting only reads candidates
    // on live routes, and crown repair may have replaced other spans in place.
    const auto render = std::span(draft.curves).subspan(draft.guide_curve_count);
    const auto live = [&](const DraftCurve &curve) { return !streams[stream_of(curve)].exterior.empty(); };
    std::size_t live_points = 0;
    for (const auto &curve : render)
        if (live(curve))
            live_points += curve.points.count;
    if (live_points == 0) {
        std::vector<DraftPoint>().swap(draft.points);
        return;
    }
    // Only pay for moving the arena when the dead space is substantial.
    if (live_points > draft.points.size() - draft.points.size() / 4)
        return;
    std::vector<DraftCurve *> ordered;
    ordered.reserve(render.size());
    for (auto &curve : render)
        if (live(curve))
            ordered.push_back(&curve);
    // Crown replacements were appended, so curve order is not span order.
    std::sort(ordered.begin(), ordered.end(), [](const auto *a, const auto *b) {
        return a->points.first < b->points.first;
    });
    std::size_t write = 0;
    for (auto *curve : ordered) {
        const auto span = curve->points;
        if (write != span.first)
            std::move(draft.points.begin() + span.first, draft.points.begin() + span.first + span.count,
                      draft.points.begin() + write);
        curve->points.first = std::uint32_t(write);
        write += span.count;
    }
    draft.points.resize(write);
    draft.points.shrink_to_fit();
}

constexpr std::size_t batch_size = 256;

struct BatchFitStats {
    unsigned ray_misses{}, thin_tier_failures{};
    double total_ms{}, footprint_ms{};
};

bool short_ascending_return(const SourceAnalysis &a, const FlowAndFeatures &f,
                            const DraftCurve &curve, std::span<const DraftPoint> points) {
    if (points.size() < 4 || curve.braid_bundle >= 0 || curve.updo_region >= 0 || curve.stem_routed ||
        curve.authored_shell_entry || curve.feature < 0)
        return false;
    const auto type = kind(f, curve.feature);
    if (type == FeatureKind::ahoge || type == FeatureKind::updo_coil || type == FeatureKind::decorative_curl ||
        type == FeatureKind::bang || type == FeatureKind::cheek_petal)
        return false;
    const float mm = a.frame.canonical_mm(1), r = a.cranial.skull_radius;
    float arc = 0.f;
    for (std::size_t i = 1; i < points.size(); ++i)
        arc += length(points[i].sample.position - points[i - 1].sample.position);
    if (arc > 52.f * mm)
        return false;
    const auto root = points.front().sample.position;
    const auto tip = points.back().sample.position;
    const auto direction = unit(tip - root);
    const auto qr = root - a.cranial.head_center;
    const auto qt = tip - a.cranial.head_center;
    return direction.z > .42f && direction.x < -.12f && tip.z > root.z + .012f * r &&
        qr.z > -.22f * r && qt.z > -.22f * r;
}

bool validate_follicle(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o,
                       DraftCurve &curve, RootedFiber &fiber, RootedFiber &short_fiber, BatchFitStats &stats) {
    const auto root = fiber.points.front().sample.position;
    const auto cover = follicle_footprint(a, root, &curve.pin);
    if (!cover) {
        ++stats.ray_misses;
        return false;
    }
    const auto thin = isolated_thin_tier(a, root, *cover);
    if (!thin)
        return true;
    if (!grow_conformal_undercoat(a, f, o, curve.pin, *thin, curve.density_key, short_fiber)) {
        ++stats.thin_tier_failures;
        return false;
    }
    curve.kind = CurveKind::conformal_undercoat;
    curve.layer = MTG_LAYER_UNDERCOAT;
    curve.thin_tier = true;
    curve.stem_routed = false;
    curve.plume_width_axis = {};
    curve.braid_bundle = curve.updo_region = invalid_id;
    curve.source_component = curve.attachment_component = a.faces[thin->wall.ref.face].component;
    curve.feature = f.feature_by_face[thin->wall.ref.face];
    curve.scalp_gather_end = short_fiber.gather;
    curve.authored_shell_entry = 0;
    std::swap(fiber, short_fiber);
    return true;
}

template <class StreamIndex>
void fit_render_batches(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o,
                        const GroomDraft &d, const ExteriorLaneLimits &limits, std::size_t n,
                        std::size_t bridge_offset, const std::vector<MasterStream> &streams,
                        const StreamIndex &stream_of, std::span<const float> offsets, std::vector<Batch> &batches) {
    std::vector<BatchFitStats> stats(batches.size());
    const auto fit_start = RootClock::now();
    struct SubTimes { double repair{}, route{}, compact{}, transplant{}, other{}; };
    std::vector<SubTimes> sub_times(batches.size());
    const bool profile_verbose = []() {
        const char *v = std::getenv("MTG_GPU_VERBOSE");
        return v && v[0] == '1';
    }();
    parallel_ranges(batches.size(), o.thread_count, 1, [&](std::size_t begin, std::size_t end) {
        std::vector<DraftPoint> exterior;
        // Time groups of independent validations, not individual follicles. Keep
        // the scratch bounded and emit in the original candidate order.
        struct Pending {
            DraftCurve curve;
            RootedFiber fiber;
            bool accepted;
        };
        std::array<Pending, 16> pending;
        RootedFiber short_fiber;
        for (auto batch = begin; batch < end; ++batch) {
            auto &b = batches[batch];
            auto &batch_stats = stats[batch];
            const auto batch_start = RootClock::now();
            const auto first = d.guide_curve_count + batch * batch_size;
            const auto last = std::min(first + batch_size, n);
            std::size_t ready = 0;
            const auto flush = [&] {
                auto group = std::span(pending).first(ready);
                const auto footprint_start = RootClock::now();
                for (auto &item : group)
                    item.accepted = validate_follicle(a, f, o, item.curve, item.fiber, short_fiber, batch_stats);
                batch_stats.footprint_ms += root_elapsed(footprint_start);
                for (auto &[curve, fiber, accepted] : group) {
                    if (!accepted)
                        continue;
                    const auto &binding = streams[curve.guide_curve_index].fiber;
                    bind_fiber(a, o, curve, fiber, curve.thin_tier ? gather_fraction(fiber) : binding.points[binding.gather].stream_u);
                    if (b.curves.empty()) {
                        const auto initial = std::min(std::size_t(32), last - first);
                        b.curves.reserve(initial);
                        b.points.reserve(initial * fiber.points.size());
                    }
                    curve.points = {std::uint32_t(b.points.size()), std::uint32_t(fiber.points.size())};
                    b.points.insert(b.points.end(), fiber.points.begin(), fiber.points.end());
                    b.curves.push_back(curve);
                }
                ready = 0;
            };
            // Failed launches and discarded thin-tier spans stay in scratch.
            // Reserve persistent storage only when a route produces a fiber.
            for (auto i = first; i < last; ++i) {
                auto &curve = pending[ready].curve;
                auto &fiber = pending[ready].fiber;
                curve = d.curves[i];
                const auto stream_id = stream_of(curve);
                const auto &stream = streams[stream_id];
                if (stream.exterior.empty())
                    continue;
                const auto input = std::span(d.points).subspan(curve.points.first, curve.points.count);
                const auto profile = fiber_profile(a, f, curve, input);
                const ScalpRoute empty;
                const auto &route = stream.routed_channel ? *stream.routed_channel :
                    stream_id < bridge_offset ? d.scalp_routes[stream_id] : empty;
                std::optional<ScalpPin> pin;
                auto plan = stream.launch;
                if (!offsets.empty())
                    plan.offset = offsets[i];
                auto &st = sub_times[batch];
                const auto t_r0 = profile_verbose ? RootClock::now() : RootClock::time_point{};
                const bool repaired = repair_stream(a, input, curve, limits, profile, exterior);
                if (profile_verbose) st.repair += root_elapsed(t_r0);
                const auto t_r1 = profile_verbose ? RootClock::now() : RootClock::time_point{};
                if (repaired)
                    pin = root_on_route(a, route, exterior, curve, profile, fiber, plan);
                if (profile_verbose) st.route += root_elapsed(t_r1);
                const auto t_r2 = profile_verbose ? RootClock::now() : RootClock::time_point{};
                if (pin)
                    compact_fiber(a, o, profile, fiber);
                if (profile_verbose) st.compact += root_elapsed(t_r2);
                const bool transplant = !pin;
                const auto t_r3 = profile_verbose ? RootClock::now() : RootClock::time_point{};
                if (transplant) {
                    exterior.clear();
                    exterior.reserve(stream.exterior.size());
                    const float offset = (curve.flyaway_key - .5f) * a.frame.canonical_mm(profile.stem ? .65f : 1.2f);
                    for (std::size_t j = 0; j < stream.exterior.size(); ++j) {
                        auto &p = exterior.emplace_back(stream.exterior[j]);
                        const auto along = stream.exterior[std::min(j + 1, stream.exterior.size() - 1)].sample.position -
                            stream.exterior[j ? j - 1 : 0].sample.position;
                        p.sample.position = p.sample.position + unit(cross(p.sample.outward, along)) * offset;
                        p.volume_depth = input.front().volume_depth;
                    }
                    exterior.front().radius = input.front().radius;
                    pin = root_on_route(a, route, exterior, curve, profile, fiber, plan);
                    if (pin)
                        compact_fiber(a, o, profile, fiber);
                }
                if (profile_verbose) st.transplant += root_elapsed(t_r3);
                if (!pin && offset_rooted_master(a, stream.fiber, curve, profile, input.front().radius,
                                                 input.front().volume_depth, fiber))
                    pin = stream.curve.pin;
                if (!pin && stream.grafted) {
                    fiber = stream.fiber;
                    pin = stream.curve.pin;
                }
                if (!pin)
                    continue;
                if (short_ascending_return(a, f, curve, fiber.points))
                    continue;
                if (profile.stem && !fiber.authored_shell_entry && has_sharp_joint(fiber.points))
                    rebuild_stem_offsets(a, stream.fiber, profile, fiber, curve.plume_width_axis);
                if (transplant)
                    restore_exterior_profile(input, fiber);
                if (a.scalp.is_explicit && a.scalp.face_binding[pin->triangle].island !=
                    a.scalp.face_binding[stream.curve.pin.triangle].island)
                    continue;
                curve.pin = *pin;
                curve.scalp_gather_end = fiber.gather;
                curve.authored_shell_entry = fiber.authored_shell_entry;
                curve.guide_curve_index = LockId(stream_id);
                if (++ready == pending.size())
                    flush();
            }
            if (ready)
                flush();
            batch_stats.total_ms = root_elapsed(batch_start);
        }
    });
    double work_ms = 0., footprint_work_ms = 0.;
    for (const auto &batch : stats) {
        root_diagnostics.footprint_ray_misses += batch.ray_misses;
        root_diagnostics.thin_tier_regrowth_failures += batch.thin_tier_failures;
        work_ms += batch.total_ms;
        footprint_work_ms += batch.footprint_ms;
    }
    // Attribute the shared parallel stage by measured worker time.
    if (work_ms > 0.)
        root_diagnostics.footprint_ms = root_elapsed(fit_start) * (footprint_work_ms / work_ms);
    if (profile_verbose && work_ms > 0.) {
        const double wall = root_elapsed(fit_start);
        double sr = 0, sro = 0, sc = 0, stp = 0;
        for (const auto &s : sub_times) { sr += s.repair; sro += s.route; sc += s.compact; stp += s.transplant; }
        std::fprintf(stderr, "[MTG-GPU] root_streams breakdown (wall=%.1fms): repair=%.1fms route=%.1fms compact=%.1fms transplant=%.1fms\n",
                     wall, wall * (sr / work_ms), wall * (sro / work_ms), wall * (sc / work_ms), wall * (stp / work_ms));
        std::fflush(stderr);
    }
}

struct RootDomain {
    ComponentId component, island;
    LockId lock;
    bool operator==(const RootDomain &) const = default;
};
struct RootDomainHash {
    std::size_t operator()(const RootDomain &d) const noexcept {
        return hash32(std::uint32_t(d.component) ^ hash32(std::uint32_t(d.island)) ^
                      hash32(std::uint32_t(d.lock) ^ 0x9e3779b9u));
    }
};

void compact_batch_points(Batch &batch) {
    // Thinning is stable and the accepted spans were appended in curve order.
    // The compacted arena is copied once at emission and released there.
    std::size_t write = 0;
    for (auto &curve : batch.curves) {
        const auto span = curve.points;
        if (write != span.first)
            std::move(batch.points.begin() + span.first, batch.points.begin() + span.first + span.count,
                      batch.points.begin() + write);
        curve.points.first = std::uint32_t(write);
        write += span.count;
    }
    batch.points.resize(write);
    if (!write)
        std::vector<DraftPoint>().swap(batch.points);
}

void select_and_refill_roots(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o, float mm,
                             std::size_t viable, std::size_t budget, const Batch &undercoat,
                             std::vector<Batch> &batches) {
    using LayerCounts = std::array<std::size_t, MTG_LAYER_HALO + 1>;
    LayerCounts available{}, layer_kept{};
    for (const auto &batch : batches)
        for (const auto &curve : batch.curves)
            ++available[curve.layer];
    layer_kept[MTG_LAYER_UNDERCOAT] = undercoat.curves.size();
    const auto selected = std::min(viable, budget - undercoat.curves.size());
    // These are soft floors. They use the live mix and keep some budget open
    // for a depleted inner or outer layer when its roots can still be placed.
    const auto inner_goal = std::min(budget / 4, std::max(budget / 8,
        undercoat.curves.size() + (viable ? std::size_t(std::uint64_t(selected) * available[MTG_LAYER_UNDERCOAT] / viable) : 0)));
    const auto canopy_goal = std::min(budget * 2 / 5, std::max(budget * 3 / 10,
        viable ? std::size_t(std::uint64_t(selected) * available[MTG_LAYER_CANOPY] / viable) : 0));
    const auto needs_layer = [&](std::int32_t layer) {
        switch (layer) {
        case MTG_LAYER_UNDERCOAT: return layer_kept[layer] < inner_goal;
        case MTG_LAYER_CANOPY: return layer_kept[layer] < canopy_goal;
        default: return false;
        }
    };
    if (selected < viable) {
        struct Candidate {
            std::size_t batch, curve;
            std::uint32_t key;
        };
        std::vector<Candidate> candidates;
        candidates.reserve(viable);
        for (std::size_t i = 0; i < batches.size(); ++i)
            for (std::size_t j = 0; j < batches[i].curves.size(); ++j)
                candidates.push_back({i, j, hash32(std::uint32_t(candidates.size()) ^ o.seed)});
        const auto curve_of = [&](std::size_t i) -> const DraftCurve & {
            const auto [b, c, key] = candidates[i];
            return batches[b].curves[c];
        };
        const float separation = .52f * mm;
        FollicleGrid roots(separation, budget);
        for (const auto &c : undercoat.curves)
            roots.add(undercoat.points[c.points.first].sample.position);
        std::vector<std::size_t> order(viable);
        std::iota(order.begin(), order.end(), 0);
        std::sort(order.begin(), order.end(), [&](auto x, auto y) { return candidates[x].key < candidates[y].key; });
        std::vector<bool> kept(viable);
        std::size_t kept_count = 0;
        const auto keep = [&](std::size_t i, float min_spacing) {
            const auto &curve = curve_of(i);
            const auto root = batches[candidates[i].batch].points[curve.points.first].sample.position;
            if (min_spacing > 0.f && !roots.clear(root, min_spacing))
                return false;
            if (min_spacing > 0.f)
                roots.add(root);
            kept[i] = true;
            ++kept_count;
            ++layer_kept[curve.layer];
            return true;
        };
        // Give each surviving lock/island a chance before a high-density
        // neighbor takes its slots. Narrow accents get the first choices.
        const auto domain_of = [&](const DraftCurve &curve) {
            return RootDomain{curve.source_component, coverage_island(a, curve.pin), curve.lock_id};
        };
        const auto narrow = [&](const DraftCurve &curve) {
            if (curve.feature < 0)
                return false;
            const auto type = kind(f, curve.feature);
            return type == FeatureKind::thin_wisp || type == FeatureKind::bang || type == FeatureKind::cheek_petal;
        };
        std::unordered_map<RootDomain, bool, RootDomainHash> domains;
        std::vector<std::size_t> unspaced;
        for (const bool accent : {true, false})
            for (const auto i : order) {
                if (kept_count == selected)
                    break;
                const auto &curve = curve_of(i);
                if (narrow(curve) != accent)
                    continue;
                auto [it, inserted] = domains.try_emplace(domain_of(curve), false);
                if (inserted)
                    unspaced.push_back(i);
                if (!it->second)
                    it->second = keep(i, separation);
            }
        // Let an overlapping rare lock use the tighter refill spacing once
        // before spending the remaining slots on already represented locks.
        for (const auto i : unspaced) {
            if (kept_count == selected)
                break;
            auto &represented = domains.find(domain_of(curve_of(i)))->second;
            if (!represented)
                represented = keep(i, .30f * mm);
        }
        for (const auto i : order) {
            if (kept_count == selected)
                break;
            if (!kept[i] && needs_layer(curve_of(i).layer))
                keep(i, separation);
        }
        for (const auto i : order) {
            if (kept_count == selected)
                break;
            if (!kept[i])
                keep(i, separation);
        }
        // As before, when spacing cannot fill the budget, retain additional
        // authored streams. Give unrepresented domains and layers priority.
        for (const auto i : unspaced) {
            if (kept_count == selected)
                break;
            if (!domains.find(domain_of(curve_of(i)))->second)
                keep(i, 0.f);
        }
        for (const auto i : order) {
            if (kept_count == selected)
                break;
            if (!kept[i] && needs_layer(curve_of(i).layer))
                keep(i, 0.f);
        }
        const auto remaining = selected - kept_count;
        const auto unkept = viable - kept_count;
        std::size_t row = 0, seen = 0;
        for (auto &batch : batches) {
            std::erase_if(batch.curves, [&](const DraftCurve &) {
                if (kept[row++])
                    return false;
                const auto previous = seen++;
                return std::uint64_t(seen) * remaining / unkept == std::uint64_t(previous) * remaining / unkept;
            });
        }
        parallel_ranges(batches.size(), o.thread_count, 4, [&](auto first, auto last) {
            for (auto i = first; i < last; ++i)
                compact_batch_points(batches[i]);
        });
    } else {
        for (std::size_t layer = 0; layer < available.size(); ++layer)
            layer_kept[layer] += available[layer];
    }
    if (selected + undercoat.curves.size() < budget && selected) {
        // When the footprint rejects more than the oversampling reserve,
        // distribute the remaining slots around viable covered follicles.
        Batch reserve;
        std::vector<std::pair<std::size_t, std::size_t>> donors;
        donors.reserve(selected);
        for (std::size_t i = 0; i < batches.size(); ++i)
            for (std::size_t j = 0; j < batches[i].curves.size(); ++j)
                donors.emplace_back(i, j);
        const auto needed = budget - selected - undercoat.curves.size();
        reserve.curves.reserve(needed);
        FollicleGrid occupied(.30f * mm, budget);
        for (const auto &[bi, ci] : donors)
            occupied.add(batches[bi].points[batches[bi].curves[ci].points.first].sample.position);
        for (const auto &curve : undercoat.curves)
            occupied.add(undercoat.points[curve.points.first].sample.position);
        std::vector<DraftPoint> offset;
        const auto try_donor = [&](std::size_t i, unsigned pass) {
            const auto [bi, ci] = donors[i];
            const auto &batch = batches[bi];
            auto curve = batch.curves[ci];
            const auto span = std::span(batch.points).subspan(curve.points.first, curve.points.count);
            const auto original = span.front().sample.position;
            const auto n = scalp_normal(a, curve.pin);
            const auto side = unit(cross(n, std::abs(n.z) < .8f ? Vec3f{0, 0, 1} : Vec3f{0, 1, 0}));
            const auto angle = 2.f * std::numbers::pi_v<float> * random01(o.seed ^ std::uint32_t(i + pass * donors.size()));
            const auto shift = (side * std::cos(angle) + cross(n, side) * std::sin(angle)) * ((.56f + .16f * pass) * mm);
            const auto pin = region_pin(a, original + shift, 1.5f * mm, {}, &curve.pin);
            if (!pin)
                return;
            const auto root = scalp_pin_position(a.scalp, *pin);
            if (!occupied.clear(root, .30f * mm))
                return;
            const auto cover = follicle_footprint(a, root, &*pin);
            if (!cover || (!curve.thin_tier && isolated_thin_tier(a, root, *cover)))
                return;
            offset.assign(span.begin(), span.end());
            bool clear = true;
            for (unsigned j = 0; j <= curve.scalp_gather_end; ++j) {
                const auto fade = 1.f - smooth(float(j) / curve.scalp_gather_end);
                offset[j].sample.position = offset[j].sample.position + (root - original) * fade;
                if (j == 0) {
                    if (a.scalp.is_explicit)
                        offset[j].sample.position = root;
                    continue;
                }
                const auto from = offset[j - 1].sample.position, to = offset[j].sample.position;
                if (j <= curve.authored_shell_entry)
                    continue; // The complete shifted approach is tested below.
                if (length(to - from) < .25f * mm || crosses_cavity(a, from, to) ||
                    open_barrier_crossed(a, from, to) ||
                    (a.explicit_head && !explicit_head_clear(a, to, 0.f))) {
                    clear = false;
                    break;
                }
            }
            if (!clear || (curve.authored_shell_entry && !authored_root_prefix_supported(a, *pin,
                std::span(offset).first(curve.authored_shell_entry + 1))))
                return;
            curve.pin = *pin;
            curve.points = {std::uint32_t(reserve.points.size()), std::uint32_t(offset.size())};
            reserve.points.insert(reserve.points.end(), offset.begin(), offset.end());
            reserve.curves.push_back(curve);
            occupied.add(root);
            ++layer_kept[curve.layer];
        };
        // Give depleted layers first use of the available offsets. Every donor
        // still gets at most one attempt per pass, using its original index.
        std::vector<bool> attempted(donors.size());
        for (unsigned pass = 0; pass < 4 && reserve.curves.size() < needed; ++pass) {
            std::fill(attempted.begin(), attempted.end(), false);
            for (std::size_t i = 0; i < donors.size() && reserve.curves.size() < needed; ++i) {
                const auto [bi, ci] = donors[i];
                if (needs_layer(batches[bi].curves[ci].layer)) {
                    try_donor(i, pass);
                    attempted[i] = true;
                }
            }
            for (std::size_t i = 0; i < donors.size() && reserve.curves.size() < needed; ++i)
                if (!attempted[i])
                    try_donor(i, pass);
        }
        batches.push_back(std::move(reserve));
    }
}

void emit_rooted_groom(const SourceAnalysis &a, GroomDraft &d, std::size_t n, std::uint32_t threads,
                       std::span<const std::optional<SurfaceHit>> master_footprints,
                       std::vector<Batch> &batches, std::vector<MasterStream> &streams) {
    d.curves.clear();
    std::vector<bool> used_stream(streams.size());
    std::vector<std::uint8_t> covered_stream(streams.size());
    parallel_ranges(streams.size(), threads, 32, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            if (i >= master_footprints.size()) {
                covered_stream[i] = 1;
                continue;
            }
            const auto &stream = streams[i];
            if (stream.exterior.empty() || stream.fiber.points.empty() || stream.curve.pin.triangle < 0)
                continue;
            const auto &cover = master_footprints[i];
            covered_stream[i] = cover && !isolated_thin_tier(a, stream.fiber.points.front().sample.position, *cover);
        }
    });
    std::size_t point_count = 0;
    for (const auto &batch : batches) {
        for (const auto &curve : batch.curves) {
            point_count += curve.points.count;
            const auto id = curve.guide_curve_index;
            if (!covered_stream[id]) {
                auto &stream = streams[id];
                stream.curve = curve;
                stream.curve.kind = CurveKind::macro_guide;
                const auto span = std::span(batch.points).subspan(curve.points.first, curve.points.count);
                stream.fiber.points.assign(span.begin(), span.end());
                stream.fiber.gather = curve.scalp_gather_end;
                stream.fiber.authored_shell_entry = curve.authored_shell_entry;
                covered_stream[id] = true;
            }
            used_stream[id] = true;
        }
    }
    for (std::size_t i = 0; i < streams.size(); ++i)
        if (used_stream[i])
            point_count += streams[i].fiber.points.size();
    if (point_count > INT32_MAX)
        throw SolveError(MTG_LIMIT_EXCEEDED, "Rooted groom exceeds Blender's point domain");
    d.points.reserve(point_count);
    d.curves.reserve(n);
    std::vector<LockId> remap(streams.size(), invalid_id);
    d.guide_curve_count = 0;
    for (std::size_t i = 0; i < streams.size(); ++i) {
        if (!used_stream[i])
            continue;
        const auto id = LockId(d.guide_curve_count++);
        remap[i] = id;
        auto curve = streams[i].curve;
        const auto &points = streams[i].fiber.points;
        if (curve.authored_shell_entry)
            ++root_diagnostics.authored_shell_guides;
        curve.lock_id = curve.guide_curve_index = id;
        curve.points = {std::uint32_t(d.points.size()), std::uint32_t(points.size())};
        d.points.insert(d.points.end(), points.begin(), points.end());
        d.curves.push_back(curve);
    }
    for (auto &batch : batches) {
        // Every batch is dense in curve order, including after thinning.
        const auto base = std::uint32_t(d.points.size());
        d.points.insert(d.points.end(), batch.points.begin(), batch.points.end());
        for (auto curve : batch.curves) {
            if (curve.authored_shell_entry) {
                root_diagnostics.authored_shell_guides += curve.kind == CurveKind::macro_guide;
                root_diagnostics.authored_shell_curves += curve.kind != CurveKind::macro_guide;
            }
            curve.lock_id = curve.guide_curve_index = remap[curve.guide_curve_index];
            curve.points.first += base;
            d.curves.push_back(curve);
        }
        batch = Batch{};
    }
    if (!d.guide_curve_count || d.curves.size() == d.guide_curve_count)
        throw SolveError(MTG_NO_GROOM, a.scalp.is_explicit ? "Explicit scalp has insufficient supported roots"
                                                            : "No complete scalp-to-tip streams with cavity clearance");
    group_motion_locks(a, d);
    root_diagnostics.guides_before_clearance = d.guide_curve_count;
}
} // namespace

Vec3f geodesic_detail::FlowBasin::direction(const SourceAnalysis &a, ScalpPin pin) const {
    const auto p = scalp_pin_position(a.scalp, pin), n = scalp_normal(a, pin);
    const auto &t = a.scalp.mesh.triangles[pin.triangle];
    const auto w = pin.barycentric;
    const std::array<float, 3> weights{w.x, w.y, w.z};
    Vec3f sum{};
    for (unsigned j = 0; j < 3; ++j) {
        const auto v = t[j];
        if (a.parting.distance(a.scalp.mesh.vertices[v]) * a.parting.distance(p) >= 0.f)
            sum = sum + unit(gradient[v]) * weights[j];
    }
    const auto slope = tangent(sum, n);
    return a.parting.mode == MTG_PART_WHORL || length(slope) < .15f ? scalp_flow(a, p, n) : unit(slope);
}

// Compaction, grafts and sibling recovery can replace the whole launch after
// fitting. Reconcile their *actual* pins in guide-first order. No changes to
// an authored chart, collision head, or to the exterior handoff witness.
void geodesic_detail::settle_launches(const SourceAnalysis &a, const FlowAndFeatures &f, GroomDraft &d,
                                      std::uint32_t thread_count) {
    if (a.scalp.is_explicit)
        return;
    const bool prof = []() { const char *v = std::getenv("MTG_GPU_VERBOSE"); return v && v[0] == '1'; }();
    const auto t_sl0 = prof ? RootClock::now() : RootClock::time_point{};
    const auto field = launch_field(a, f, d);
    const double field_ms = prof ? root_elapsed(t_sl0) : 0.0;
    std::size_t prof_fast = 0, prof_spoke = 0, prof_disc = 0, prof_spoke_iters = 0, prof_disc_iters = 0;
    double prof_spoke_ms = 0.0, prof_disc_ms = 0.0, prof_opp_ms = 0.0;
    const float mm = a.frame.canonical_mm(1.f), r = a.cranial.skull_radius;
    FollicleGrid occupied(.52f * mm, d.curves.size());
    // Use the robust local bank vote as a data term. A tiny disconnected
    // sheet cannot pull the field on the other bank across the valley.
    std::vector<Vec3f> votes(2 * a.scalp.mesh.triangles.size());
    for (const auto &c : std::span(d.curves).first(d.guide_curve_count)) {
        if (c.pin.triangle < 0 || c.points.count < 3)
            continue;
        const auto p = std::span(d.points).subspan(c.points.first, c.points.count);
        const auto x = p.front().sample.position;
        const auto n = scalp_normal(a, c.pin);
        const auto vote = tangent(unit(p[c.scalp_gather_end].sample.position - x), n);
        const auto cell = 2 * c.pin.triangle + (a.parting.distance(x) >= 0.f);
        votes[cell] = votes[cell] + vote;
    }
    // Penalise genuinely colliding launch directions, not converging
    // channels on opposite sides of a tie or whorl. The grid contains only
    // committed sites; candidate iteration never mutates a neighbor.
    struct Neighbor {
        Vec3f point, direction;
        ComponentId component;
        int tier, region, bundle;
    };
    std::unordered_map<Cell, std::vector<Neighbor>, CellHash> local;
    local.reserve(d.curves.size());
    const float pitch = 1.65f * mm;
    std::vector<Vec3f> directions(d.guide_curve_count);
    std::vector<Vec3f> trial, best;
    std::vector<float> stations;
    std::vector<std::int8_t> original_support;
    const auto launch_stations = [mm](auto pos, unsigned join, std::vector<float> &u) {
        u.resize(join + 1);
        float arc = 0.f;
        for (unsigned j = 1; j <= join; ++j) {
            arc += length(pos(j) - pos(j - 1));
            u[j] = arc;
        }
        for (unsigned j = 1; j < join; ++j)
            u[j] /= std::max(arc, .01f * mm);
    };
    // Carry each unit chord into the next joint. Both CPU replay and the
    // GPU request builder use the same ordered turn and crossing tests.
    const auto measure_spoke = [&](auto pos, std::span<const Vec3f> points, unsigned join, unsigned last,
                                   Vec3f dir, float &minimum, float &turning, bool &crosses) {
        auto direction = dir;
        for (unsigned j = 1; j <= last; ++j) {
            const auto p = j <= join ? points[j - 1] : pos(j - 1);
            const auto q = j <= join ? points[j] : pos(j);
            const auto outgoing = j == last ? Vec3f{} : unit((j < join ? points[j + 1] : pos(j + 1)) - q);
            if (j <= join) {
                if (length(q - p) < .08f * mm || dot(direction, outgoing) < .747f)
                    return false;
                turning += length(direction - outgoing);
            }
            minimum = std::min(minimum, dot(dir, direction));
            if (!crosses && j <= join + 2)
                crosses = crosses_part(a, p, q);
            direction = outgoing;
        }
        return true;
    };
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    struct SettleGpuCandidate {
        unsigned k{};
        ScalpPin pin{};
        Vec3f normal{}, dir{};
        std::uint32_t point_offset{}, point_count{};
        float cost{};
        std::size_t gpu_index{};
    };
    struct SettleGpuPlan {
        bool pred_crowded{}, pred_oppose{};
        std::vector<Vec3f> points;
        std::vector<SettleGpuCandidate> spoke, disc;
    };
    constexpr unsigned prepared_disc_count = 24;
    const bool settle_gpu_enabled = d.gpu_accel && !a.explicit_head && !a.scalp.is_explicit;
    bool settle_gpu_ready = false;
    std::vector<SettleGpuPlan> settle_gpu_plans(settle_gpu_enabled ? d.curves.size() : 0);
    std::vector<GpuSettleTrialDesc> settle_gpu_trials;
    std::vector<GpuSettleSegmentDesc> settle_gpu_segments;
    std::vector<GpuSettleTrialResult> settle_gpu_results;
    std::unordered_map<Cell, std::vector<std::pair<std::size_t, Vec3f>>, CellHash> original_root_grid;
    const float render_spacing = .25f * mm;
    if (settle_gpu_enabled) {
        original_root_grid.reserve(d.curves.size());
        const float root_inverse = 1.f / render_spacing;
        for (std::size_t j = 0; j < d.curves.size(); ++j) {
            const auto &curve = d.curves[j];
            if (curve.points.count)
                original_root_grid[cell_at(d.points[curve.points.first].sample.position, root_inverse)].push_back(
                    {j, d.points[curve.points.first].sample.position});
        }
    }
#endif
    for (std::size_t i = 0; i < d.curves.size(); ++i) {
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
        if (settle_gpu_enabled && !settle_gpu_ready && i == d.guide_curve_count) {
            const auto gpu_stage_start = RootClock::now();
            parallel_ranges(d.curves.size() - d.guide_curve_count, thread_count, 32,
                            [&](std::size_t first, std::size_t last_render) {
                std::vector<Vec3f> candidate_points;
                std::vector<float> candidate_stations;
                for (std::size_t rr = first; rr < last_render; ++rr) {
                    const std::size_t ci = d.guide_curve_count + rr;
                    auto &plan = settle_gpu_plans[ci];
                    const auto &curve = d.curves[ci];
                    const auto path = std::span(d.points).subspan(curve.points.first, curve.points.count);
                    const unsigned join = curve.scalp_gather_end;
                    if (join < 2 || join + 1 >= path.size() || curve.pin.triangle < 0 || curve.authored_shell_entry)
                        continue;
                    const auto pos = [&](unsigned j) { return path[j].sample.position; };
                    const auto root = pos(0);
                    const auto n = scalp_normal(a, curve.pin);
                    const auto launch = unit(pos(1) - root);
                    const auto slope = field.direction(a, curve.pin);
                    const auto vote = votes[2 * curve.pin.triangle + (a.parting.distance(root) >= 0.f)];
                    auto target = unit(slope + unit(tangent(vote, n)) * std::min(2.f, length(vote) * .48f));
                    if (curve.guide_curve_index >= 0 && unsigned(curve.guide_curve_index) < d.guide_curve_count) {
                        const auto &master = d.curves[curve.guide_curve_index];
                        const auto master_root = d.points[master.points.first].sample.position;
                        if (length(root - master_root) < .20f * r && !crosses_part(a, root, master_root) &&
                            curve.braid_bundle == master.braid_bundle)
                            target = unit(target + tangent(directions[curve.guide_curve_index], n) * .58f);
                    }
                    const unsigned last = std::min<unsigned>(static_cast<unsigned>(path.size() - 1), join + 4);
                    const auto run = unit(pos(last) - pos(join));
                    const auto along = unit(tangent(launch, n));
                    const bool pred_crowded = [&] {
                        const auto cell = cell_at(root, 1.f / render_spacing);
                        for (int z = -1; z <= 1; ++z)
                            for (int y = -1; y <= 1; ++y)
                                for (int x = -1; x <= 1; ++x) {
                                    const auto it = original_root_grid.find({cell.x + x, cell.y + y, cell.z + z});
                                    if (it == original_root_grid.end())
                                        continue;
                                    for (const auto &entry : it->second)
                                        if (entry.first < ci && dot(root - entry.second, root - entry.second) < render_spacing * render_spacing)
                                            return true;
                                }
                        return false;
                    }();
                    float worst = 1.f, bend = 0.f;
                    Vec3f limiting = run;
                    bool split = false;
                    for (unsigned j = 1; j <= last; ++j) {
                        const auto direction = unit(pos(j) - pos(j - 1));
                        if (dot(launch, direction) < worst) {
                            worst = dot(launch, direction);
                            limiting = direction;
                        }
                        if (j <= join + 1 && j > 1)
                            bend += length(direction - unit(pos(j - 1) - pos(j - 2)));
                        split |= j <= join + 2 && crosses_part(a, pos(j - 1), pos(j));
                    }
                    const bool jet = dot(launch, n) > .88f;
                    const bool pred_oppose = dot(along, target) < .12f;
                    plan.pred_crowded = pred_crowded;
                    plan.pred_oppose = pred_oppose;
                    if (!pred_crowded && !split && !jet && !pred_oppose && worst > .04f)
                        continue;
                    const auto outgoing = unit(tangent(worst < .12f ? limiting : run, n));
                    const auto desired = unit(target * (pred_oppose ? 1.25f : .70f) + outgoing * (worst < .04f ? 1.85f : .60f) +
                                              along * (pred_oppose ? .15f : .60f));
                    const auto axis = unit(cross(n, desired));
                    const auto shift = std::min(.14f * r, std::max(length(pos(join) - root) * .60f, 2.f * mm));
                    const auto score = [&](Vec3f dir, Vec3f normal, float minimum, bool crosses) {
                        return 3.f * std::max(0.f, .08f - minimum) +
                               1.3f * std::max(0.f, .48f - dot(unit(tangent(dir, normal)), target)) +
                               3.f * std::max(0.f, dot(dir, normal) - .82f) + (crosses ? 3.f : 0.f);
                    };
                    const float phase = random01(std::uint32_t(ci)) * 6.2831853f;
                    const bool recapture = split && curve.braid_bundle < 0 && curve.updo_region < 0 && on_part(a, pos(join));
                    launch_stations(pos, join, candidate_stations);
                    const unsigned spoke_count = recapture ? 21u : (pred_crowded || split || jet || worst < -.12f ? 13u : 6u);
                    candidate_points.resize(join + 1);
                    for (unsigned k = 0; k < spoke_count; ++k) {
                        const float theta = phase + 2.399963f * k;
                        const auto jitter = (axis * std::cos(theta) + desired * std::sin(theta)) * (render_spacing * (1.2f + .65f * k));
                        Vec3f move = jitter;
                        if (k < 5) {
                            const float weight = std::array{1.f, .62f, .34f, .18f, .09f}[k];
                            move = (along * (pred_oppose ? .48f : .16f) - desired) * (shift * weight);
                            if (split && on_part(a, root)) {
                                const auto side = std::copysign(1.f, a.parting.distance(pos(join + 1)));
                                move.y = side * std::max(.85f * mm, side * (a.parting.distance(root) + move.y)) - a.parting.distance(root);
                            }
                            if (pred_crowded)
                                move = move + jitter * .45f;
                        } else if (k < 10 && (split || jet || worst < -.12f)) {
                            const auto distance = std::min(.16f * r, .93f * length(pos(1) - root));
                            move = (outgoing * -.86f + axis * (.33f * (float(k) - 7.f))) * distance;
                            if (split) {
                                const auto side = std::copysign(1.f, a.parting.distance(pos(join)));
                                move.y = a.parting.at(root.x + move.x).y - root.y + side * (1.f + .75f * (k - 5)) * mm;
                            }
                        } else if (k >= 10) {
                            move = jitter * .35f;
                        }
                        if (k >= 13) {
                            const auto exit = pos(join);
                            const auto side = std::copysign(1.f, a.parting.distance(exit));
                            const float xx = exit.x + (float((k - 13) % 4) - 2.5f) * .046f * r;
                            const auto knot = a.parting.at(xx);
                            move = Vec3f{xx, knot.y + side * (k < 17 ? .014f : .042f) * r, knot.z} - root;
                        }
                        const auto seat = region_pin(a, root + move, .045f * r, {}, &curve.pin);
                        if (!seat)
                            continue;
                        const auto x = scalp_pin_position(a.scalp, *seat);
                        const auto delta = x - root;
                        if (length(delta) > (k >= 13 ? .30f : .18f) * r || aperture_zone(a, x) ||
                            (!split && crosses_part(a, root, x)))
                            continue;
                        const auto normal = scalp_normal(a, *seat);
                        if (dot(normal, n) < .78f)
                            continue;
                        auto &points = candidate_points;
                        points[0] = x; points[join] = pos(join);
                        for (unsigned j = 1; j < join; ++j) {
                            const float u = candidate_stations[j];
                            points[j] = pos(j) + delta * (k >= 5 && k < 10 ? 1.f - u : (1.f - u) * (1.f - u));
                            if (k >= 13)
                                points[j] = pos(j) + delta * (1.f - u) + normal * (std::sin(std::numbers::pi_v<float> * u) * 1.25f * mm);
                            if (split && on_part(a, points[j])) {
                                const auto side = std::copysign(1.f, a.parting.distance(pos(join)));
                                points[j].y += side * std::clamp(.38f * mm - side * a.parting.distance(points[j]), 0.f, .08f * r);
                            }
                        }
                        const auto dir = unit(points[1] - x);
                        if (dot(dir, normal) < std::min(.07f, dot(launch, n) - .025f))
                            continue;
                        float minimum = 1.f, turning = 0.f;
                        bool crosses = false;
                        const bool valid = measure_spoke(pos, points, join, last, dir, minimum, turning, crosses);
                        if (!valid || (crosses && !split) || (minimum < -.19f && minimum < worst - .015f) ||
                            (turning > std::max(1.22f, bend + .045f) && minimum <= worst + .10f && (!split || crosses)))
                            continue;
                        const float candidate = score(dir, normal, minimum, crosses) + .16f * length(delta) / shift +
                                                1.6f * std::max(0.f, turning - bend);
                        const auto point_offset = static_cast<std::uint32_t>(plan.points.size());
                        plan.points.insert(plan.points.end(), points.begin(), points.end());
                        plan.spoke.push_back({k, *seat, normal, dir, point_offset,
                                              static_cast<std::uint32_t>(points.size()), candidate});
                    }
                    if (pred_crowded) {
                        const float limit = std::min(.46f * length(pos(1) - root), 8.f * mm);
                        for (unsigned k = 0; k < prepared_disc_count; ++k) {
                            const float theta = phase + 2.399963f * k;
                            const auto seed = hash32(std::uint32_t(ci) ^ (k * 0x9e3779b9u));
                            const float width = k < 16 ? std::min(limit, render_spacing * (1.f + 1.2f * k)) :
                                                std::sqrt(random01(seed)) * limit;
                            const auto x = root + (axis * std::cos(theta) + desired * std::sin(theta)) * width;
                            const auto seat = pin_to_scalp(a.scalp, x, .05f * r);
                            if (!seat)
                                continue;
                            const auto y = scalp_pin_position(a.scalp, *seat);
                            const auto point_offset = static_cast<std::uint32_t>(plan.points.size());
                            plan.points.push_back(y);
                            plan.points.push_back(pos(1));
                            plan.disc.push_back({k, *seat, {}, {}, point_offset, 2u});
                        }
                    }
                }
            });
            const std::size_t n_render = d.curves.size() - d.guide_curve_count;
            std::vector<std::size_t> trial_base(n_render + 1u, 0u);
            std::vector<std::size_t> seg_base(n_render + 1u, 0u);
            std::size_t spoke_count = 0, disc_count = 0;
            for (std::size_t ri = 0; ri < n_render; ++ri) {
                const std::size_t ci = d.guide_curve_count + ri;
                const auto &plan = settle_gpu_plans[ci];
                const unsigned join = d.curves[ci].scalp_gather_end;
                spoke_count += plan.spoke.size();
                disc_count += plan.disc.size();
                trial_base[ri + 1u] = trial_base[ri] + plan.spoke.size() + plan.disc.size();
                seg_base[ri + 1u] = seg_base[ri] + plan.spoke.size() * std::size_t(join) + plan.disc.size();
            }
            settle_gpu_trials.resize(trial_base.back());
            settle_gpu_segments.resize(seg_base.back());
            const float shell_reach = a.frame.canonical_mm(4.2f);
            const float bed_reach = std::max(.083f * r, a.frame.scene_mm(12.f));
            parallel_ranges(n_render, thread_count, 256, [&](std::size_t r0, std::size_t r1) {
                for (std::size_t ri = r0; ri < r1; ++ri) {
                    auto &plan = settle_gpu_plans[d.guide_curve_count + ri];
                    std::size_t ti = trial_base[ri];
                    std::size_t si = seg_base[ri];
                    const auto fill_cand = [&](SettleGpuCandidate &candidate) {
                        const auto points = std::span<const Vec3f>(plan.points).subspan(candidate.point_offset, candidate.point_count);
                        candidate.gpu_index = ti;
                        settle_gpu_trials[ti++] = {static_cast<std::uint32_t>(si), candidate.point_count - 1u,
                                                   shell_reach, bed_reach};
                        for (unsigned j = 1; j < points.size(); ++j) {
                            const auto p = points[j - 1], q = points[j];
                            // Match the CPU station schedule even at length thresholds.
                            const float len = length(q - p);
                            const auto extra = len <= 2.f * shell_reach ? 0u :
                                static_cast<std::uint32_t>(std::ceil(len / (4.f * shell_reach)));
                            settle_gpu_segments[si++] = {p.x, p.y, p.z, extra, q.x, q.y, q.z, 0.f};
                        }
                    };
                    for (auto &candidate : plan.spoke)
                        fill_cand(candidate);
                    for (auto &candidate : plan.disc)
                        fill_cand(candidate);
                }
            });
            const auto gpu_dispatch_start = RootClock::now();
            const auto before = d.gpu_accel->stats();
            const bool gpu_ok = !settle_gpu_trials.empty() &&
                d.gpu_accel->validate_settle_launch_trials(settle_gpu_trials, settle_gpu_segments, settle_gpu_results);
            const auto after = d.gpu_accel->stats();
            const double dispatch_elapsed = root_elapsed(gpu_dispatch_start);
            const double prep_elapsed = root_elapsed(gpu_stage_start) - dispatch_elapsed;
            d.gpu_accel->note_settle_launches(dispatch_elapsed, after.dispatches - before.dispatches);
            settle_gpu_ready = gpu_ok;
            if (prof) {
                std::fprintf(stderr, "[MTG-GPU] settle_launches: curves=%zu spoke_trials=%zu disc_trials=%zu dispatches=%u prep=%.1fms gpu=%.1fms\n",
                             n_render, spoke_count, disc_count,
                             after.dispatches - before.dispatches, prep_elapsed, dispatch_elapsed);
            }
        }
#endif
        auto &c = d.curves[i];
        auto path = std::span(d.points).subspan(c.points.first, c.points.count);
        const auto pos = [&](unsigned j) { return path[j].sample.position; };
        const unsigned join = c.scalp_gather_end;
        if (join < 2 || join + 1 >= path.size() || c.pin.triangle < 0 || c.authored_shell_entry)
            continue;
        const auto root = pos(0), n = scalp_normal(a, c.pin);
        const auto launch = unit(pos(1) - root);
        const auto slope = field.direction(a, c.pin);
        const auto vote = votes[2 * c.pin.triangle + (a.parting.distance(root) >= 0.f)];
        auto target = unit(slope + unit(tangent(vote, n)) * std::min(2.f, length(vote) * .48f));
        const bool guide = i < d.guide_curve_count;
        if (!guide && c.guide_curve_index >= 0 && unsigned(c.guide_curve_index) < d.guide_curve_count) {
            const auto &master = d.curves[c.guide_curve_index];
            const auto p = d.points[master.points.first].sample.position;
            if (length(root - p) < .20f * r && !crosses_part(a, root, p) && c.braid_bundle == master.braid_bundle)
                target = unit(target + tangent(directions[c.guide_curve_index], n) * .58f);
        }
        const auto last = std::min(unsigned(path.size() - 1), join + 4);
        const auto run = unit(pos(last) - pos(join));
        const auto along = unit(tangent(launch, n));
        const float spacing = (guide ? .46f : .25f) * mm;
        const bool crowded = !occupied.clear(root, spacing);
        // No sites are added until commit. Nearby trials can reuse the
        // same 27-cell lookup without reusing a position-dependent score.
        std::optional<Cell> neighbor_cell;
        std::array<const std::vector<Neighbor> *, 27> neighbors;
        unsigned neighbor_count = 0;
        const auto opposition = [&](Vec3f x, Vec3f dir, Vec3f normal) {
            const auto v = tangent(dir, normal);
            if (length(v) < .24f)
                return 0.f;
            const auto key = cell_at(x, 1.f / pitch);
            if (!neighbor_cell || !(*neighbor_cell == key)) {
                neighbor_cell = key;
                neighbor_count = 0;
                for (int l = -1; l <= 1; ++l)
                    for (int m = -1; m <= 1; ++m)
                        for (int k = -1; k <= 1; ++k) {
                            const auto it = local.find({key.x + k, key.y + m, key.z + l});
                            if (it != local.end())
                                neighbors[neighbor_count++] = &it->second;
                        }
            }
            const auto heading = unit(v);
            float penalty = 0.f;
            for (unsigned bucket = 0; bucket < neighbor_count; ++bucket) {
                for (const auto &other : *neighbors[bucket]) {
                    if (other.component != c.source_component || other.tier != c.foreground_tier ||
                        other.region != c.updo_region || other.bundle != c.braid_bundle)
                        continue;
                    const float angle = dot(heading, other.direction);
                    if (angle >= -.24f || length(x - other.point) > pitch || crosses_part(a, x, other.point))
                        continue;
                    penalty = std::max(penalty, -.24f - angle);
                }
            }
            return penalty;
        };
        const auto commit = [&] {
            occupied.add(pos(0));
            const auto v = tangent(unit(pos(1) - pos(0)), scalp_normal(a, c.pin));
            if (length(v) >= .24f) {
                auto &cell = local[cell_at(pos(0), 1.f / pitch)];
                if (cell.size() < 24)
                    cell.push_back({pos(0), unit(v), c.source_component, c.foreground_tier, c.updo_region, c.braid_bundle});
            }
        };
        const auto t_opp0 = prof ? RootClock::now() : RootClock::time_point{};
        const auto conflict = opposition(root, launch, n);
        if (prof) prof_opp_ms += root_elapsed(t_opp0);
        float worst = 1.f, bend = 0.f;
        Vec3f limiting = run;
        bool split = false;
        for (unsigned j = 1; j <= last; ++j) {
            const auto direction = unit(pos(j) - pos(j - 1));
            if (dot(launch, direction) < worst) {
                worst = dot(launch, direction);
                limiting = direction;
            }
            if (j <= join + 1 && j > 1)
                bend += length(direction - unit(pos(j - 1) - pos(j - 2)));
            split |= j <= join + 2 && crosses_part(a, pos(j - 1), pos(j));
        }
        const bool jet = dot(launch, n) > .88f;
        const bool oppose = dot(along, target) < .12f || conflict > 0.f;
        if (guide)
            directions[i] = launch;
        auto pin = c.pin;
        best.clear();
        if (!crowded && !split && !jet && !oppose && worst > .04f) {
            ++prof_fast;
            commit();
            continue;
        }
        ++prof_spoke;
        const auto t_sp0 = prof ? RootClock::now() : RootClock::time_point{};
        // Minimise the worst handoff angle, not just the first joint. Extend
        // the approach upstream along the bank rather than folding the tip.
        const auto outgoing = unit(tangent(worst < .12f ? limiting : run, n));
        const auto desired = unit(target * (oppose ? 1.25f : .70f) + outgoing * (worst < .04f ? 1.85f : .60f) +
                                  along * (oppose ? .15f : .60f));
        const auto axis = unit(cross(n, desired));
        const auto shift = std::min(.14f * r, std::max(length(pos(join) - root) * .60f, 2.f * mm));
        const auto score = [&](Vec3f dir, Vec3f normal, float minimum, bool crosses) {
            return 3.f * std::max(0.f, .08f - minimum) +
                   1.3f * std::max(0.f, .48f - dot(unit(tangent(dir, normal)), target)) +
                   3.f * std::max(0.f, dot(dir, normal) - .82f) + (crosses ? 3.f : 0.f);
        };
        float cost = score(launch, n, worst, split) + 2.4f * conflict + (crowded ? .55f : 0.f);
        original_support.assign(join + 1, -1);
        const auto supported_original = [&](unsigned j) {
            auto &cached = original_support[j];
            if (cached < 0)
                cached = scalp_approach_supported(a, pos(j - 1), pos(j), false);
            return cached != 0;
        };
        const float phase = random01(std::uint32_t(i)) * 6.2831853f;
        const bool recapture = split && c.braid_bundle < 0 && c.updo_region < 0 && on_part(a, pos(join));
        const unsigned spoke_count = recapture ? 21u : (crowded || split || jet || worst < -.12f ? 13u : 6u);
        // Only approach support can be certified in advance. The roof hit is
        // needed for tier classification, and cavity_clear includes aperture tests.
        const auto consider_spoke = [&](ScalpPin seat, std::span<const Vec3f> points, Vec3f dir,
                                        Vec3f normal, float candidate, unsigned k, bool approach_certified) {
            const auto x = points.front();
            if (candidate >= cost || !occupied.clear(x, k >= 10 ? .06f * mm : spacing))
                return false;
            if (candidate < cost)
                candidate += 2.4f * opposition(x, dir, normal);
            if (candidate >= cost)
                return false;
            const auto roof = follicle_footprint(a, x);
            if (!roof || (!c.thin_tier && isolated_thin_tier(a, x, *roof)))
                return false;
            if (a.explicit_head && !explicit_head_clear(a, x, path.front().radius + .055f * mm))
                return false;
            for (unsigned j = 1; j <= join; ++j) {
                const auto p = points[j - 1], q = points[j];
                if (!cavity_clear(a, p, q) ||
                    (a.explicit_head && (open_barrier_crossed(a, p, q) ||
                     !explicit_head_clear(a, q, path[j].radius + .055f * mm) ||
                     !explicit_head_clear(a, mix(p, q, .5f), path[j].radius + .055f * mm))))
                    return false;
                if (!approach_certified && !scalp_approach_supported(a, p, q, false) &&
                    !(length(q - pos(j)) < 1.2f * mm && length(p - pos(j - 1)) < 1.2f * mm &&
                      !supported_original(j)))
                    return false;
            }
            pin = seat;
            cost = candidate;
            best.assign(points.begin(), points.begin() + join);
            return cost < .10f;
        };
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
        const auto *plan = settle_gpu_ready && !guide ? &settle_gpu_plans[i] : nullptr;
        if (plan && (plan->pred_crowded != crowded || plan->pred_oppose != oppose))
            plan = nullptr;
        const auto certified = [&](const SettleGpuCandidate &candidate) {
            return candidate.gpu_index < settle_gpu_results.size() &&
                   settle_gpu_results[candidate.gpu_index].packed == 1u;
        };
        if (plan) {
            for (const auto &candidate : plan->spoke) {
                ++prof_spoke_iters;
                const auto points = std::span<const Vec3f>(plan->points).subspan(candidate.point_offset, candidate.point_count);
                if (consider_spoke(candidate.pin, points, candidate.dir, candidate.normal, candidate.cost,
                                   candidate.k, certified(candidate)))
                    break;
            }
        } else
#endif
        {
            trial.resize(join + 1);
            launch_stations(pos, join, stations);
            for (unsigned k = 0; k < spoke_count; ++k) {
                ++prof_spoke_iters;
                const float theta = phase + 2.399963f * k;
                const auto jitter = (axis * std::cos(theta) + desired * std::sin(theta)) * (spacing * (1.2f + .65f * k));
                Vec3f move = jitter;
                if (k < 5) {
                    const float weight = std::array{1.f, .62f, .34f, .18f, .09f}[k];
                    move = (along * (oppose ? .48f : .16f) - desired) * (shift * weight);
                    if (split && on_part(a, root)) {
                        const auto side = std::copysign(1.f, a.parting.distance(pos(join + 1)));
                        move.y = side * std::max(.85f * mm, side * (a.parting.distance(root) + move.y)) -
                                 a.parting.distance(root);
                    }
                    if (crowded)
                        move = move + jitter * .45f;
                } else if (k < 10 && (split || jet || worst < -.12f)) {
                    // A deep emergence can only turn gradually. Re-seat upstream
                    // of its outgoing direction at several lateral positions.
                    const auto distance = std::min(.16f * r, .93f * length(pos(1) - root));
                    move = (outgoing * -.86f + axis * (.33f * (float(k) - 7.f))) * distance;
                    if (split) {
                        const auto side = std::copysign(1.f, a.parting.distance(pos(join)));
                        move.y = a.parting.at(root.x + move.x).y - root.y + side * (1.f + .75f * (k - 5)) * mm;
                    }
                } else if (k >= 10) {
                    move = jitter * .35f;
                }
                if (k >= 13) {
                    // Move onto the exit bank, then search longitudinally for a
                    // recessed bed. At a curved seam a pure Y shift is not enough.
                    const auto exit = pos(join);
                    const float side = std::copysign(1.f, a.parting.distance(exit));
                    const float x = exit.x + (float((k - 13) % 4) - 2.5f) * .046f * r;
                    const auto knot = a.parting.at(x);
                    const auto y = knot.y + side * (k < 17 ? .014f : .042f) * r;
                    move = Vec3f{x, y, knot.z} - root;
                }
                const auto seat = region_pin(a, root + move, .045f * r, {}, &c.pin);
                if (!seat)
                    continue;
                const auto x = scalp_pin_position(a.scalp, *seat);
                const auto delta = x - root;
                if (length(delta) > (k >= 13 ? .30f : .18f) * r || aperture_zone(a, x) ||
                    (!split && crosses_part(a, root, x)))
                    continue;
                const auto normal = scalp_normal(a, *seat);
                if (dot(normal, n) < .78f)
                    continue;
                trial[0] = x;
                trial[join] = pos(join);
                for (unsigned j = 1; j < join; ++j) {
                    const float u = stations[j];
                    trial[j] = pos(j) + delta * (k >= 5 && k < 10 ? 1.f - u : (1.f - u) * (1.f - u));
                    if (k >= 13) {
                        // Transport the original rise and arrest the lateral
                        // advance at the crest, retaining the release tangent.
                        trial[j] = pos(j) + delta * (1.f - u);
                        trial[j] = trial[j] + normal * (std::sin(std::numbers::pi_v<float> * u) * 1.25f * mm);
                    }
                    if (split && on_part(a, trial[j])) {
                        const float side = std::copysign(1.f, a.parting.distance(pos(join)));
                        trial[j].y += side * std::clamp(.38f * mm - side * a.parting.distance(trial[j]), 0.f, .08f * r);
                    }
                }
                const auto dir = unit(trial[1] - x);
                if (dot(dir, normal) < std::min(.07f, dot(launch, n) - .025f))
                    continue;
                float minimum = 1.f, turning = 0.f;
                bool crosses = false;
                const bool valid = measure_spoke(pos, trial, join, last, dir, minimum, turning, crosses);
                if (!valid || (crosses && !split) || (minimum < -.19f && minimum < worst - .015f))
                    continue;
                if (turning > std::max(1.22f, bend + .045f) && minimum <= worst + .10f && (!split || crosses))
                    continue;
                const auto candidate = score(dir, normal, minimum, crosses) + .16f * length(delta) / shift +
                                       1.6f * std::max(0.f, turning - bend);
                if (consider_spoke(*seat, trial, dir, normal, candidate, k, false))
                    break;
            }
        }
        if (prof) prof_spoke_ms += root_elapsed(t_sp0);
        // A projected spoke can collapse to a rim or an already saturated
        // cell. Search the actual chart disc at increasing radius, keeping
        // the first fixed control and all later witnesses intact. This also
        // handles grafted lanes whose deep shaft has no local roof.
        if (best.empty() && crowded) {
            ++prof_disc;
            const auto t_dc0 = prof ? RootClock::now() : RootClock::time_point{};
            const float limit = std::min(.46f * length(pos(1) - root), 8.f * mm);
            const bool root_aperture = aperture_zone(a, root);
            const auto disc_tangent = unit(tangent(pos(1) - root, n));
            const auto consider_disc = [&](unsigned k, ScalpPin seat, Vec3f y, bool approach_certified) {
                const float separation = k < 16 ? .76f * spacing : k < 32 ? .26f * spacing : .028f * mm;
                const float distance = length(y - root);
                if (distance > limit || turn_cos(y, pos(1), pos(2)) < .745f)
                    return false;
                const auto dir = unit(pos(1) - y);
                if (dot(dir, limiting) < std::min(-.16f, worst - .025f))
                    return false;
                const auto normal = scalp_normal(a, seat);
                if (dot(dir, normal) < std::min(.04f, dot(launch, n) - .02f) ||
                    crosses_part(a, root, y) || (!split && crosses_part(a, y, pos(1))) ||
                    (!root_aperture && aperture_zone(a, y)) || !occupied.clear(y, separation) ||
                    (k < 16 && opposition(y, dir, normal) > .14f))
                    return false;
                if (!cavity_clear(a, y, pos(1)) ||
                    (a.explicit_head &&
                     (open_barrier_crossed(a, y, pos(1)) ||
                      !explicit_head_clear(a, y, path.front().radius + .055f * mm) ||
                      !explicit_head_clear(a, mix(y, pos(1), .5f), path.front().radius + .055f * mm))) ||
                    !follicle_footprint(a, y) ||
                    (!approach_certified && !scalp_approach_supported(a, y, pos(1), false) &&
                     (distance > 1.2f * mm || supported_original(1))))
                    return false;
                best.resize(join);
                best[0] = y;
                for (unsigned j = 1; j < join; ++j)
                    best[j] = pos(j);
                pin = seat;
                return true;
            };
            unsigned disc_start = 0;
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
            if (plan) {
                for (const auto &candidate : plan->disc) {
                    ++prof_disc_iters;
                    if (consider_disc(candidate.k, candidate.pin, plan->points[candidate.point_offset], certified(candidate)))
                        break;
                }
                disc_start = prepared_disc_count;
            }
#endif
            for (unsigned k = disc_start; best.empty() && k < 112; ++k) {
                ++prof_disc_iters;
                const float theta = phase + 2.399963f * k;
                const auto seed = hash32(std::uint32_t(i) ^ (k * 0x9e3779b9u));
                std::optional<ScalpPin> seat;
                if (k < 44) {
                    const float width = k < 16 ? std::min(limit, spacing * (1.f + 1.2f * k))
                                               : std::sqrt(random01(seed)) * (k < 32 ? limit : std::min(limit, 1.18f * mm));
                    const auto x = root + (axis * std::cos(theta) + desired * std::sin(theta)) * width;
                    seat = pin_to_scalp(a.scalp, x, .05f * r);
                } else if (k < 80) {
                    const float width = std::sqrt(random01(seed)) * std::min(limit, 1.18f * mm);
                    // Walk inward on the same simplex if a rim clamp or a
                    // very narrow supported sector defeats radial samples.
                    const float t = std::sqrt(random01(seed + 1)), u = random01(seed + 2);
                    const Vec3f bary{1.f - t, t * u, t * (1.f - u)};
                    const auto to = scalp_pin_position(a.scalp, {c.pin.triangle, bary});
                    const float scale = std::min(1.f, std::min(limit, width) / std::max(.01f * mm, length(to - root)));
                    const auto w = mix(c.pin.barycentric, bary, scale);
                    seat = ScalpPin{c.pin.triangle, w, scalp_pin_uv(a.scalp, c.pin.triangle, w)};
                } else {
                    const float radius = std::min(limit, 3.5f * mm) * std::sqrt(random01(seed + 1));
                    seat = pin_to_scalp(a.scalp, root + (disc_tangent * std::cos(theta) +
                                        cross(n, disc_tangent) * std::sin(theta)) * radius);
                }
                if (seat && consider_disc(k, *seat, scalp_pin_position(a.scalp, *seat), false))
                    break;
            }
            if (prof) prof_disc_ms += root_elapsed(t_dc0);
        }
        if (!best.empty()) {
            c.pin = pin;
            path.front().sample.outward = scalp_normal(a, pin);
            for (unsigned j = 0; j < join; ++j)
                path[j].sample.position = best[j];
            // Reparameterise only the prefix; preserve the donor's bind
            // station at the gather and every measured exterior station.
            assign_arc_stations(path.first(join + 1), 0.f, path[join].stream_u);
            if (guide)
                directions[i] = unit(best[1] - best[0]);
        }
        commit();
    }
    if (prof) {
        std::fprintf(stderr,
            "[MTG-GPU] settle_launches breakdown (total=%.1fms): field=%.1fms opp=%.1fms spoke=%.1fms(%zu/%zu) disc=%.1fms(%zu/%zu) fast=%zu\n",
            root_elapsed(t_sl0), field_ms, prof_opp_ms, prof_spoke_ms, prof_spoke, prof_spoke_iters,
            prof_disc_ms, prof_disc, prof_disc_iters, prof_fast);
        std::fflush(stderr);
    }
}

void root_groom(const SourceAnalysis &a, const FlowAndFeatures &f, const GeodesicField &g,
                const SolveOptions &o, GroomDraft &d) {
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    // Upload the immutable exterior/cavity BVH once for this solve. The same
    // shared accelerator is consumed by rooted refinement later in the pass.
    if ((o.render_budget() >= 4096u || d.curves.size() >= 4096u) && !d.gpu_accel)
        d.gpu_accel = GpuSurfaceAccel::create(a, d.gpu_attempt);
#endif
    const auto limits = exterior_lane_limits(a);
    const auto n = d.curves.size();
    const auto render_candidates = n - d.guide_curve_count;
    root_diagnostics = {};
    const auto stage = RootClock::now();
    const auto bridge_offset = d.scalp_routes.size();
    auto stream_of = [bridge_offset](const DraftCurve &curve) {
        return curve.kind == CurveKind::crown_bridge ? bridge_offset + std::size_t(curve.guide_curve_index) :
            std::size_t(curve.scalp_route);
    };
    std::vector<float> offsets;
    std::vector<MasterStream> streams(bridge_offset + d.guide_curve_count);
    const bool prof_rg = []() { const char *v = std::getenv("MTG_GPU_VERBOSE"); return v && v[0] == '1'; }();
    double t_plan_ms = 0., t_masters_ms = 0., t_compact_ms = 0., t_render_ms = 0.;
    {
        std::vector<std::vector<std::size_t>> lanes(streams.size());
        for (std::size_t i = 0; i < n; ++i)
            lanes[stream_of(d.curves[i])].push_back(i);
        const auto t0 = prof_rg ? RootClock::now() : RootClock::time_point{};
        offsets = plan_launches(a, f, d, lanes, streams);
        if (prof_rg) t_plan_ms = root_elapsed(t0);
        const auto t1 = prof_rg ? RootClock::now() : RootClock::time_point{};
        fit_root_masters(a, f, g, o, d, limits, bridge_offset, lanes, streams);
        if (prof_rg) t_masters_ms = root_elapsed(t1);
    }
    {
        const auto t2 = prof_rg ? RootClock::now() : RootClock::time_point{};
        compact_exterior_candidates(d, streams, stream_of);
        if (prof_rg) t_compact_ms = root_elapsed(t2);
    }
    std::vector<Batch> batches((render_candidates + batch_size - 1) / batch_size);
    {
        const auto t3 = prof_rg ? RootClock::now() : RootClock::time_point{};
        fit_render_batches(a, f, o, d, limits, n, bridge_offset, streams, stream_of, offsets, batches);
        if (prof_rg) t_render_ms = root_elapsed(t3);
    }
    if (prof_rg) {
        std::fprintf(stderr, "[MTG-GPU] root_groom pre+render: plan=%.1fms masters=%.1fms compact=%.1fms render=%.1fms\n",
                     t_plan_ms, t_masters_ms, t_compact_ms, t_render_ms);
        std::fflush(stderr);
    }
    const auto budget = std::size_t(o.render_budget());
    const float mm = a.frame.canonical_mm(1);
    const auto refill_start = RootClock::now();
    root_diagnostics.streams_ms = std::chrono::duration<double, std::milli>(refill_start - stage).count()
                                  - root_diagnostics.footprint_ms;
    d.footprint_rejections = root_diagnostics.footprint_ray_misses + root_diagnostics.thin_tier_regrowth_failures;
    // Masters and accepted batches own their points now. Release replaced
    // crown spans and unused candidate points before coverage and refill.
    std::vector<DraftPoint>().swap(d.points);
    std::vector<ScalpRoute>().swap(d.scalp_routes);
    std::vector<std::uint8_t> live_streams(streams.size());
    std::size_t viable = 0;
    for (const auto &batch : batches) {
        viable += batch.curves.size();
        for (const auto &curve : batch.curves)
            live_streams[curve.guide_curve_index] = 1;
    }

    // Use the same measured lanes for orientation and guide binding. The
    // canopy density is read before allocating any new roots.
    const float coverage_pitch = 2.3f * mm;
    const float guide_pitch = .14f * a.cranial.skull_radius;
    const float inverse_guide = 1.f / guide_pitch;
    CoverageCounts canopy;
    std::unordered_map<Cell, std::vector<std::size_t>, CellHash> near_guides;
    // These indices identify the original masters. Their root positions and
    // pins stay fixed through guide lookup and the emission coverage check.
    // Undercoat appends new masters, and emission replaces pins only afterward.
    std::vector<std::optional<SurfaceHit>> master_footprints(streams.size());
    // A single global nearest-surface prefilter removes empty master columns
    // before the exact radial follicle raycast. A GPU miss is conservative: the
    // exact ray cannot hit a triangle when no exterior triangle exists within
    // the same reach, while all positive cases still use the CPU predicate.
    std::vector<std::uint8_t> master_gpu_possible(streams.size(), 1u);
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    if (d.gpu_accel && !a.scalp.is_explicit && !streams.empty()) {
        std::vector<GpuNearestQuery> queries;
        std::vector<std::size_t> query_streams;
        queries.reserve(streams.size());
        query_streams.reserve(streams.size());
        const auto gpu_before = d.gpu_accel->stats();
        const auto gpu_start = RootClock::now();
        for (std::size_t i = 0; i < streams.size(); ++i) {
            if (streams[i].exterior.empty())
                continue;
            const auto root = streams[i].fiber.points.front().sample.position;
            queries.push_back({root.x, root.y, root.z, .63f * a.cranial.skull_radius});
            query_streams.push_back(i);
        }
        std::vector<GpuNearestHit> hits;
        if (d.gpu_accel->nearest_exterior_batch(queries, hits))
            for (std::size_t q = 0; q < query_streams.size(); ++q)
                master_gpu_possible[query_streams[q]] = hits[q].face >= 0 || (hits[q].flags & gpu_replay_mask) != 0u;
        const auto gpu_after = d.gpu_accel->stats();
        const auto gpu_elapsed = root_elapsed(gpu_start);
        const auto gpu_dispatches = gpu_after.dispatches - gpu_before.dispatches;
        d.gpu_accel->note_root_streams(gpu_elapsed, gpu_dispatches);
        char verbose[2]{};
        std::size_t verbose_len = 0;
        getenv_s(&verbose_len, verbose, sizeof(verbose), "MTG_GPU_VERBOSE");
        if (verbose[0] == '1')
            std::fprintf(stderr, "[MTG-GPU] root_streams master prefilter: queries=%zu dispatches=%u elapsed_ms=%.3f\n",
                         queries.size(), gpu_dispatches, gpu_elapsed);
    }
#endif
    parallel_ranges(streams.size(), o.thread_count, 32, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto &stream = streams[i];
            if (!stream.exterior.empty() && master_gpu_possible[i])
                master_footprints[i] = follicle_footprint(a, stream.fiber.points.front().sample.position, &stream.curve.pin);
        }
    });
    for (std::size_t i = 0; i < streams.size(); ++i) {
        if (!master_footprints[i])
            continue;
        const auto &stream = streams[i];
        const auto &pts = stream.fiber.points;
        const auto root = pts.front().sample.position;
        near_guides[cell_at(root, inverse_guide)].push_back(i);
        if (!live_streams[i])
            continue;
        for (std::size_t j = stream.fiber.gather; j + 1 < pts.size(); ++j) {
            const auto p = pts[j].sample.position, q = pts[j + 1].sample.position;
            if (p.z < a.cranial.head_center.z - .30f * a.cranial.skull_radius)
                continue;
            const auto ns = std::max(1u, unsigned(std::ceil(length(q - p) / coverage_pitch)));
            const auto face = pts[j].sample.support.face;
            const auto component = face >= 0 ? a.faces[face].component : stream.curve.source_component;
            for (unsigned k = 0; k < ns; ++k)
                ++canopy[{cell_at(mix(p, q, float(k) / ns), 1.f / coverage_pitch), component}];
        }
    }
    // Count the shafts along viewing columns over the scalp. At the sides,
    // spatial density at the outer wall alone misses a gap between lock banks.
    CoverageCounts head_coverage;
    if (a.explicit_head && a.explicit_head->closed_oriented) {
        const auto center = a.cranial.head_center;
        const auto r = a.cranial.skull_radius;
        for (const auto &batch : batches)
            for (const auto &curve : batch.curves) {
                const auto path = std::span(batch.points).subspan(curve.points.first, curve.points.count);
                for (unsigned i = curve.scalp_gather_end; i + 1 < path.size(); ++i) {
                    const auto p = path[i].sample.position - center, q = path[i + 1].sample.position - center;
                    if (p.z < -.25f * r || dot(p, p) > 3.7f * r * r)
                        continue;
                    const auto u = unit(p), v = unit(q);
                    const auto steps = std::max(1u, unsigned(std::ceil(length(u - v) * r / coverage_pitch)));
                    const auto face = path[i].sample.support.face;
                    const auto component = face >= 0 ? a.faces[face].component : curve.source_component;
                    for (unsigned k = 0; k < steps; ++k)
                        ++head_coverage[{cell_at(unit(mix(u, v, float(k) / steps)) * r, 1.f / coverage_pitch), component}];
                }
            }
    }
    CoverageCounts root_coverage;
    std::size_t bridged_candidates = 0;
    if (a.scalp.is_explicit)
        for (const auto &batch : batches)
            for (const auto &curve : batch.curves) {
                const auto root = batch.points[curve.points.first].sample.position;
                ++root_coverage[{cell_at(root, 1.f / coverage_pitch), curve.source_component, coverage_island(a, curve.pin)}];
                bridged_candidates += curve.authored_shell_entry != 0;
            }
    GpuAccelStats undercoat_gpu_before{};
    if (d.gpu_accel)
        undercoat_gpu_before = d.gpu_accel->stats();
    auto matches = undercoat_matches(a, f, o, d.gpu_accel.get(), canopy, head_coverage, root_coverage, coverage_pitch);
    if (prof_rg && d.gpu_accel) {
        const auto after = d.gpu_accel->stats();
        std::fprintf(stderr, "[MTG-GPU] undercoat_matches: queries=%zu dispatches=%u gpu_ms=%.1f\n",
                     matches.size(), after.root_refill_dispatches - undercoat_gpu_before.root_refill_dispatches,
                     after.root_refill_ms - undercoat_gpu_before.root_refill_ms);
        std::fflush(stderr);
    }
    Batch undercoat;
    const float spacing = 1.48f * mm;
    const bool closed_head = a.explicit_head && a.explicit_head->closed_oriented;
    auto live_guides = std::count_if(streams.begin(), streams.end(), [](const auto &stream) {
        return !stream.exterior.empty() && !stream.fiber.points.empty();
    });
    const auto undercoat_goal = std::max((closed_head || a.scalp.is_explicit) ? std::min(budget / 5u, std::size_t(12800)) :
        std::min(budget / 13u, std::size_t(4600)), budget - std::min(viable, budget));
    // As the measured outer lanes return, reserve less of their budget for
    // the separate inner layer. An unfillable outer slot still permits fill.
    const auto loft_budget = std::size_t(std::lerp(float(undercoat_goal),
        float(std::max(budget / 12u, budget - std::min(viable, budget))),
        float(bridged_candidates) / float(std::max(std::size_t(1), viable))));
    const auto reserve_count = std::min(undercoat_goal, matches.size());
    FollicleGrid fill_roots(spacing, reserve_count);
    undercoat.curves.reserve(reserve_count);
    undercoat.points.reserve(10 * reserve_count);
    struct Growth {
        std::size_t index;
        Vec3f root;
        float separation;
        RootedFiber fiber;
        std::optional<ScalpPin> pin;
        bool displaced;
    };
    // Growth reads only the match and immutable surfaces. A wall fill can
    // move the root, so its spacing-dependent fallback stays available at commit.
    const auto extend = [&](const UndercoatMatch &match, ScalpPin pin, RootedFiber &fiber) {
        if (match.seat.thickness >= 4.2f * mm && !match.surface_seed && !match.head_bed && !match.authored_loft)
            extend_rear_undercoat(a, scalp_pin_position(a.scalp, pin), fiber);
    };
    const auto grow = [&](Growth &item) {
        const auto &match = matches[item.index];
        auto &fiber = item.fiber;
        const auto variation = random01(match.id);
        std::optional<ScalpPin> pin;
        if (match.authored_loft) {
            if (grow_authored_loft(a, f, o, match, variation, fiber))
                pin = match.pin;
        } else if (match.head_bed) {
            if (grow_head_bed(a, f, o, match, variation, fiber))
                pin = match.pin;
        } else if (match.surface_seed && grow_recessed_bed(a, o, match, variation, fiber)) {
            pin = match.pin;
        } else if (!match.surface_seed) {
            pin = grow_wall_fill(a, f, o, match, variation, fiber);
        }
        item.displaced = pin && !match.authored_loft && !match.head_bed && !match.surface_seed;
        if (!pin && !match.authored_loft && !match.head_bed &&
            grow_conformal_undercoat(a, f, o, match.pin, match.seat, variation, fiber))
            pin = match.pin;
        if (pin)
            extend(match, *pin, fiber);
        item.pin = pin;
    };
    const auto emit_undercoat = [&](Growth &item) {
        const auto &match = matches[item.index];
        auto &fiber = item.fiber;
        auto pin = item.pin;
        const auto root = item.root;
        if (!pin || (match.authored_loft && root_diagnostics.authored_loft_curves >= loft_budget) ||
            !fill_roots.clear(root, item.separation))
            return;
        const auto component = a.faces[match.seat.wall.ref.face].component;
        const auto cell = cell_at(root, inverse_guide);
        std::size_t id = streams.size();
        float best = 4.f * guide_pitch;
        const int reach = match.head_bed ? 2 : 1;
        const auto same_island = [&](const DraftCurve &curve) {
            return a.scalp.face_binding[curve.pin.triangle].island == a.scalp.face_binding[match.pin.triangle].island;
        };
        for (int z = -reach; z <= reach; ++z)
            for (int y = -reach; y <= reach; ++y)
                for (int x = -reach; x <= reach; ++x) {
                    const auto found = near_guides.find({cell.x + x, cell.y + y, cell.z + z});
                    if (found == near_guides.end())
                        continue;
                    for (const auto k : found->second) {
                        const auto &guide = streams[k];
                        if (a.scalp.is_explicit && !same_island(guide.curve))
                            continue;
                        const float cost = length(root - guide.fiber.points.front().sample.position) +
                            (guide.curve.source_component == component ? 0.f : .42f * guide_pitch);
                        if (cost < best) {
                            id = k;
                            best = cost;
                        }
                    }
                }
        // A sparse patch needs a local guide of its own. Do not tie its
        // undercoat to a distant guide that steers a different scalp patch.
        const auto q = root - a.cranial.head_center;
        const bool rear_gap = !a.scalp.is_explicit && !a.explicit_head && q.x < 0.f &&
            q.z < .40f * a.cranial.skull_radius && (id == streams.size() || best > .34f * guide_pitch);
        const bool make_guide = live_guides < o.max_macro_locks && (rear_gap ||
            (match.authored_loft && (id == streams.size() || best > .45f * guide_pitch)));
        if (id == streams.size() && !make_guide)
            return;
        if (item.displaced && !fill_roots.clear(scalp_pin_position(a.scalp, *pin), item.separation)) {
            if (!grow_conformal_undercoat(a, f, o, match.pin, match.seat, random01(match.id), fiber))
                return;
            pin = match.pin;
            extend(match, *pin, fiber);
        }
        DraftCurve curve;
        curve.kind = CurveKind::conformal_undercoat;
        curve.layer = MTG_LAYER_UNDERCOAT;
        curve.pin = *pin;
        curve.feature = f.feature_by_face[match.seat.wall.ref.face];
        curve.source_component = curve.attachment_component = component;
        if (make_guide)
            id = streams.size();
        curve.guide_curve_index = LockId(id);
        curve.scalp_gather_end = fiber.gather;
        curve.density_key = random01(match.id + 2);
        curve.flyaway_key = random01(match.id + 3);
        curve.feather_tip = true;
        const float gather_u = make_guide ? gather_fraction(fiber) : streams[id].fiber.points[streams[id].fiber.gather].stream_u;
        bind_fiber(a, o, curve, fiber, gather_u);
        if (make_guide) {
            auto &stream = streams.emplace_back();
            stream.curve = curve;
            stream.curve.kind = CurveKind::macro_guide;
            stream.fiber = fiber;
            near_guides[cell].push_back(id);
            ++live_guides;
        }
        curve.points = {std::uint32_t(undercoat.points.size()), std::uint32_t(fiber.points.size())};
        undercoat.points.insert(undercoat.points.end(), fiber.points.begin(), fiber.points.end());
        undercoat.curves.push_back(curve);
        root_diagnostics.head_bed_curves += match.head_bed;
        root_diagnostics.authored_loft_curves += match.authored_loft;
        root_diagnostics.authored_loft_guides += make_guide && match.authored_loft;
        fill_roots.add(scalp_pin_position(a.scalp, *pin));
        d.thin_shell_curves += match.seat.thickness < 4.2f * mm;
    };
    // Occupancy only grows. Reject already blocked roots before dispatch,
    // then replay each block in input order against every newly added root
    // and guide. Return the exact consumed cursor, even on a mid-block stop.
    constexpr std::size_t block_size = 256;
    std::vector<Growth> work(o.thread_count == 1 ? 1 : block_size);
    const auto fill = [&](std::size_t goal, auto eligible) {
        std::size_t cursor = 0;
        while (cursor < matches.size() && undercoat.curves.size() < goal) {
            std::size_t count = 0;
            for (; cursor < matches.size() && count < work.size(); ++cursor) {
                const auto &match = matches[cursor];
                if (!eligible(match, cursor) ||
                    (match.authored_loft && root_diagnostics.authored_loft_curves >= loft_budget))
                    continue;
                const auto root = scalp_pin_position(a.scalp, match.pin);
                const float separation = match.seam ? spacing * .08f : match.head_bed ? spacing * .56f :
                    match.surface_seed ? spacing * .62f : match.sparse ? spacing * .72f : spacing;
                if (!fill_roots.clear(root, separation))
                    continue;
                auto &item = work[count++];
                item.index = cursor;
                item.root = root;
                item.separation = separation;
            }
            if (count == 1) {
                grow(work.front());
            } else if (count) {
                parallel_ranges(count, o.thread_count, 4, [&](auto first, auto last) {
                    for (auto i = first; i < last; ++i)
                        grow(work[i]);
                });
            }
            for (std::size_t j = 0; j < count; ++j) {
                emit_undercoat(work[j]);
                if (undercoat.curves.size() >= goal)
                    return work[j].index + 1;
            }
        }
        return cursor;
    };
    const auto seam = [](const UndercoatMatch &match, std::size_t) { return match.seam; };
    fill(std::min<std::size_t>(220, undercoat_goal), seam);
    // The rear guide reserve and bun seam replay may exceed the soft goal.
    const auto unlimited = std::numeric_limits<std::size_t>::max();
    if (!a.scalp.is_explicit && !a.explicit_head)
        fill(unlimited, [&](const UndercoatMatch &match, std::size_t) {
            if (match.seam)
                return false;
            const auto q = scalp_pin_position(a.scalp, match.pin) - a.cranial.head_center;
            return q.x < 0.f && q.z < .40f * a.cranial.skull_radius;
        });
    if (f.has_updo_bun)
        fill(unlimited, seam);
    std::size_t bed_cursor = 0;
    if (closed_head || a.scalp.is_explicit)
        bed_cursor = fill(undercoat_goal * 3 / 4, [](const UndercoatMatch &match, std::size_t) {
            return match.head_bed || match.authored_loft;
        });
    fill(std::min(undercoat_goal, undercoat.curves.size() + undercoat_goal / 3),
         [](const UndercoatMatch &match, std::size_t) { return match.surface_seed && !match.seam; });
    fill(undercoat_goal, [&](const UndercoatMatch &match, std::size_t i) {
        return !match.seam && (!match.authored_loft || i >= bed_cursor);
    });
    d.undercoat_curves = std::uint32_t(undercoat.curves.size());

    const auto t_sel0 = prof_rg ? RootClock::now() : RootClock::time_point{};
    const double t_undercoat_ms = prof_rg ? root_elapsed(refill_start) : 0.;
    select_and_refill_roots(a, f, o, mm, viable, budget, undercoat, batches);
    const double t_sel_ms = prof_rg ? root_elapsed(t_sel0) : 0.;
    const auto t_emit0 = prof_rg ? RootClock::now() : RootClock::time_point{};
    batches.push_back(std::move(undercoat));
    emit_rooted_groom(a, d, n, o.thread_count, master_footprints, batches, streams);
    const double t_emit_ms = prof_rg ? root_elapsed(t_emit0) : 0.;
    if (prof_rg) {
        std::fprintf(stderr, "[MTG-GPU] root_refill breakdown: undercoat=%.1fms select_refill=%.1fms emit=%.1fms\n",
                     t_undercoat_ms, t_sel_ms, t_emit_ms);
        std::fflush(stderr);
    }
    d.rejected_candidate_curves = std::uint32_t(render_candidates - viable);
    // Render candidates include crown additions, but not guides or later refills.
    d.postpass.candidates_synthesized = render_candidates;
    d.postpass.candidates_surviving_rooting = viable;
    root_diagnostics.refill_ms = root_elapsed(refill_start);
}

namespace {
// Measure the input charts, not the welded manifold. Two sides of a VRM
// ribbon often have identical XYZ at their UV seams and weld into a solid.
float cutout_peak(const MtgTextureView &t) {
    const auto stride = t.row_stride_bytes ? t.row_stride_bytes / sizeof(float) : 4ull * t.width;
    const auto threshold = (std::uint64_t(t.width) * t.height + 99) / 100;
    std::uint64_t transparent = 0;
    float peak = 0.f;
    for (unsigned y = 0; y < t.height; ++y) {
        const auto *row = t.pixels_rgba + y * stride;
        for (unsigned x = 0; x < t.width; ++x) {
            const float alpha = row[4ull * x + 3];
            peak = std::max(peak, alpha);
            transparent += alpha < .95f;
        }
        if (transparent >= threshold && peak >= 1.f)
            return 1.f;
    }
    return transparent >= threshold ? peak : -1.f;
}

// A common untextured card is one quad wide. Walk both rims together so
// a curved fringe does not collapse to the chord of its planar projection.
bool ribbon_chart(const SourceAnalysis &a, HairStrip &strip) {
    std::unordered_map<VertexId, VertexId> next;
    for (const auto &f : strip.facets) {
        const auto t = a.mesh.triangles[f.face];
        for (int k = 0; k < 3; ++k) {
            const int h = a.topology.twin[3 * f.face + k];
            const auto v = t[(k + 1) % 3], w = t[(k + 2) % 3];
            if (h < 0 || a.mesh.triangles[h / 3][(h + 2) % 3] != v || a.mesh.triangles[h / 3][(h + 1) % 3] != w)
                next[v] = w;
        }
    }
    const auto n = next.size();
    if (n % 2 || n != strip.facets.size() + 2)
        return false;
    std::vector<VertexId> rim;
    auto v = a.mesh.triangles[strip.facets.front().face][0];
    while (next.contains(v)) {
        rim.push_back(v);
        v = next.extract(v).mapped();
    }
    if (rim.size() != n || v != rim.front())
        return false;
    const auto at = [&](auto i) { return a.mesh.vertices[rim[i % n]]; };
    const auto bend = [&](auto i) { return 1.f - dot(unit(at(i) - at(i + n - 1)), unit(at(i + 1) - at(i))); };
    std::size_t start = 0;
    float best = -1.f;
    for (std::size_t i = 0; i < n / 2; ++i) {
        const auto j = i + n / 2;
        const float score = bend(i) + bend(i + 1) + bend(j) + bend(j + 1);
        if (score > best) {
            best = score;
            start = i;
        }
    }
    std::unordered_map<VertexId, Vec2f> coords;
    for (std::size_t i = 0; i < n / 2; ++i) {
        coords[rim[(start + n - i) % n]] = {0.f, float(i)};
        coords[rim[(start + 1 + i) % n]] = {1.f, float(i)};
    }
    for (auto &f : strip.facets) {
        for (int k = 0; k < 3; ++k)
            f.uv[k] = coords.at(a.mesh.triangles[f.face][k]);
        const auto [lo, hi] = std::minmax({f.uv[0].y, f.uv[1].y, f.uv[2].y});
        if (hi - lo != 1.f)
            return false;
    }
    return true;
}

// Without UVs a narrow planar strip still has a well-defined principal
// axis. Project only for the chart coordinates, never for the traced XYZ.
void planar_chart(const SourceAnalysis &a, HairStrip &strip) {
    Vec3f center{}, normal{};
    for (const auto &facet : strip.facets) {
        const auto &info = a.faces[facet.face];
        normal = normal + info.normal * info.twice_area;
        for (auto v : a.mesh.triangles[facet.face])
            center = center + a.mesh.vertices[v];
    }
    center = center * (1.f / (3 * strip.facets.size()));
    Vec3f axis = a.mesh.vertices[a.mesh.triangles[strip.facets.front().face][0]] - center;
    for (int pass = 0; pass < 8; ++pass) {
        Vec3f next{};
        for (const auto &facet : strip.facets)
            for (auto v : a.mesh.triangles[facet.face]) {
                const auto d = a.mesh.vertices[v] - center;
                next = next + d * dot(d, axis);
            }
        axis = unit(next);
    }
    const auto side = unit(cross(normal, axis));
    for (auto &facet : strip.facets)
        for (int k = 0; k < 3; ++k) {
            const auto d = a.mesh.vertices[a.mesh.triangles[facet.face][k]] - center;
            facet.uv[k] = {dot(d, side), dot(d, axis)};
        }
}

bool measure_strip(const SourceAnalysis &a, HairStrip &strip, bool mapped) {
    if (!mapped && !ribbon_chart(a, strip))
        planar_chart(a, strip);
    float lo[2]{INFINITY, INFINITY}, hi[2]{-INFINITY, -INFINITY};
    for (const auto &f : strip.facets)
        for (const auto uv : f.uv) {
            lo[0] = std::min(lo[0], uv.x);
            lo[1] = std::min(lo[1], uv.y);
            hi[0] = std::max(hi[0], uv.x);
            hi[1] = std::max(hi[1], uv.y);
        }
    if (!(hi[0] > lo[0] && hi[1] > lo[1]))
        return mapped && !strip.mask && hi[0] == lo[0] && hi[1] == lo[1] && measure_strip(a, strip, false);
    Vec3f ends[2][2]{};
    unsigned count[2][2]{};
    for (const auto &f : strip.facets)
        for (int k = 0; k < 3; ++k) {
            const auto p = a.mesh.vertices[a.mesh.triangles[f.face][k]];
            for (int d = 0; d < 2; ++d) {
                const float v = d ? f.uv[k].y : f.uv[k].x;
                const float t = (v - lo[d]) / (hi[d] - lo[d]);
                if (t < .05f || t > .95f) {
                    const int end = t > .5f;
                    ends[d][end] = ends[d][end] + p;
                    ++count[d][end];
                }
            }
        }
    for (int d = 0; d < 2; ++d)
        for (int k = 0; k < 2; ++k)
            ends[d][k] = ends[d][k] * (1.f / std::max(1u, count[d][k]));
    const int along = length(ends[1][1] - ends[1][0]) >= length(ends[0][1] - ends[0][0]);
    strip.ends[0] = ends[along][0];
    strip.ends[1] = ends[along][1];
    strip.left = lo[1 - along];
    strip.right = hi[1 - along];
    if (!along)
        for (auto &f : strip.facets)
            for (auto &uv : f.uv)
                std::swap(uv.x, uv.y);
    return length(strip.ends[1] - strip.ends[0]) > a.frame.scene_mm(2.f);
}
} // namespace

std::vector<HairStrip> find_hair_strips(const MeshView &m, const SourceAnalysis &a) {
    const auto slot = [&](FaceId f) {
        return m.triangle_material_slot.empty() ? (m.materials.empty() ? -1 : 0) : m.triangle_material_slot[f];
    };
    const auto seam = [&](FaceId f, int k, HalfEdgeId h) {
        if (m.triangle_uv.empty())
            return false;
        const auto *uv = m.triangle_uv.data();
        for (int j : {1, 2}) {
            const auto l = uv + 6ull * f + 2 * ((k + j) % 3);
            const auto r = uv + 6ull * (h / 3) + 2 * ((h + 3 - j) % 3);
            if (l[0] != r[0] || l[1] != r[1])
                return true;
        }
        return false;
    };
    // A material split or smooth glTF UV-seam vertex split alone must not turn
    // a closed sculpt into cards. Treat a position-welded index split as an
    // open strip boundary only across a genuine sharp crease/fold edge.
    const auto boundary = [&](FaceId face, int k, HalfEdgeId h) {
        if (h < 0)
            return true;
        const auto &t = a.mesh.triangles[face];
        const auto &o = a.mesh.triangles[h / 3];
        const bool split = t[(k + 1) % 3] != o[(h + 2) % 3] ||
                           t[(k + 2) % 3] != o[(h + 1) % 3];
        return split && dot(a.faces[face].normal, a.faces[h / 3].normal) < .65f;
    };
    std::vector<HairStrip> strips;
    std::vector<std::uint8_t> seen(a.faces.size());
    std::unordered_map<const MtgTextureView *, float> masks;
    double total = 0., ribbons = 0.;
    std::vector<FaceId> queue;
    for (FaceId first = 0; first < int(a.faces.size()); ++first) {
        if (seen[first] || a.faces[first].classification != FaceClass::exterior)
            continue;
        const auto material = slot(first);
        HairStrip strip;
        float perimeter = 0.f, open_length = 0.f;
        queue.assign(1, first);
        seen[first] = 1;
        for (std::size_t i = 0; i < queue.size(); ++i) {
            const auto face = queue[i];
            strip.area += .5f * a.faces[face].twice_area;
            auto &facet = strip.facets.emplace_back();
            facet.face = face;
            const auto t = a.mesh.triangles[face];
            for (int k = 0; k < 3; ++k) {
                if (!m.triangle_uv.empty()) {
                    const auto *uv = m.triangle_uv.data() + 6ull * face + 2 * k;
                    facet.uv[k] = {uv[0], uv[1]};
                }
                const auto h = a.topology.twin[3 * face + k];
                const auto v = t[(k + 1) % 3], w = t[(k + 2) % 3];
                const bool open = boundary(face, k, h);
                if (open || slot(h / 3) != material || seam(face, k, h)) {
                    const float edge = length(a.mesh.vertices[v] - a.mesh.vertices[w]);
                    perimeter += edge;
                    if (open)
                        open_length += edge;
                } else if (!seen[h / 3]) {
                    seen[h / 3] = 1;
                    queue.push_back(h / 3);
                }
            }
        }
        total += strip.area;
        if (!open_length || strip.facets.size() < 2)
            continue;
        if (material >= 0 && !m.triangle_uv.empty()) {
            if (const auto *tex = m.materials[material].base_color) {
                const auto [it, fresh] = masks.try_emplace(tex);
                if (fresh)
                    it->second = cutout_peak(*tex);
                if (it->second >= 0.f) {
                    strip.mask = tex;
                    strip.peak_alpha = it->second;
                }
            }
        }
        // P^2/A = 16 for a square, 21.33 for a 3:1 strip. Require both
        // elongation and overwhelming area support, not just many UV islands.
        if (!strip.mask && m.triangle_indices.size() > 6 &&
            (open_length < .5f * perimeter || perimeter * perimeter < 18.f * strip.area))
            continue;
        // Zero-span end caps of thick ribbons are not separate locks. A
        // genuinely missing UV domain can still use the geometric chart.
        if (!measure_strip(a, strip, !m.triangle_uv.empty()))
            continue;
        ribbons += strip.area;
        strips.push_back(std::move(strip));
    }
    if (strips.empty() || ribbons < .90 * total ||
        (strips.size() == 1 && !strips.front().mask && m.triangle_indices.size() > 6))
        return {};
    return strips;
}

namespace {
struct LaneSegment {
    FaceId face;
    Vec3f start, end; // Barycentric on the same face, including at seams.
    float station, length;
};

// Intersect a constant transverse coordinate with the original triangles.
// This follows curved and twisted cards, without hopping across nearby layers.
void slice_strip(const SourceAnalysis &a, const HairStrip &strip, float u, bool reverse,
                 std::vector<LaneSegment> &segments) {
    constexpr Vec3f basis[]{{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
    segments.clear();
    for (const auto &f : strip.facets) {
        float v[2];
        Vec3f w[2];
        int hits = 0;
        for (int k = 0; k < 3; ++k) {
            const int j = (k + 1) % 3;
            const auto l = f.uv[k], r = f.uv[j];
            if ((l.x <= u) == (r.x <= u))
                continue;
            const auto t = (u - l.x) / (r.x - l.x);
            w[hits] = mix(basis[k], basis[j], t);
            v[hits++] = std::lerp(l.y, r.y, t);
        }
        if (hits != 2 || v[0] == v[1])
            continue;
        const auto d = length(position(a, {f.face, w[0]}) - position(a, {f.face, w[1]}));
        if (d <= 1.e-9f)
            continue;
        const int start = (v[0] > v[1]) != reverse;
        segments.push_back({f.face, w[start], w[1 - start], reverse ? -v[start] : v[start], d});
    }
    std::sort(segments.begin(), segments.end(), [](auto &x, auto &y) {
        return std::tie(x.station, x.face) < std::tie(y.station, y.face);
    });
}

// Clip to a connected painted interval, not just the opacity at a triangle
// centroid or at sparse output controls. Traverse at half-texel spacing.
float paint_lane(const MeshView &m, const SourceAnalysis &a, const HairStrip &strip,
                 std::vector<LaneSegment> &segments, float threshold) {
    float arc = 0.f;
    unsigned used = 0;
    for (auto seg : segments) {
        if (used) {
            const auto &last = segments[used - 1];
            if (length(position(a, {last.face, last.end}) - position(a, {seg.face, seg.start})) >
                a.frame.canonical_mm(.05f))
                break;
        }
        bool clipped = false;
        if (strip.mask) {
            const auto *p = m.triangle_uv.data() + 6ull * seg.face;
            const auto uv = [&](Vec3f b) {
                return Vec2f{p[0] * b.x + p[2] * b.y + p[4] * b.z, p[1] * b.x + p[3] * b.y + p[5] * b.z};
            };
            const auto l = uv(seg.start), r = uv(seg.end);
            const float span = std::max(std::abs(l.x - r.x) * strip.mask->width, std::abs(l.y - r.y) * strip.mask->height);
            const int steps = int(std::clamp(std::ceil(2.f * span), 1.f, 8192.f));
            int first = -1, last = -1;
            for (int i = 0; i <= steps; ++i) {
                const float t = float(i) / steps;
                if (sample_opacity(*strip.mask, {std::lerp(l.x, r.x, t), std::lerp(l.y, r.y, t)}) >= threshold) {
                    if (first < 0)
                        first = i;
                    last = i;
                } else if (used || first >= 0) {
                    clipped = true;
                    break;
                }
            }
            if (first >= last) {
                if (used)
                    break;
                continue;
            }
            const auto from = seg.start;
            seg.start = mix(from, seg.end, float(first) / steps);
            seg.end = mix(from, seg.end, float(last) / steps);
            seg.length *= float(last - first) / steps;
        }
        seg.station = arc;
        arc += seg.length;
        segments[used++] = seg;
        if (clipped)
            break;
    }
    segments.resize(used);
    return arc;
}

struct StripFiber {
    DraftCurve curve;
    RootedFiber fiber;
};

bool sample_strip(const MeshView &m, const SourceAnalysis &a, const SolveOptions &o, const HairStrip &strip,
                  float u, bool reverse, unsigned seed, std::vector<LaneSegment> &segments, StripFiber &out) {
    slice_strip(a, strip, u, reverse, segments);
    const float mm = a.frame.canonical_mm(1);
    const float threshold = strip.mask ? std::max(1.e-5f, strip.peak_alpha * (.5f + .12f * random01(seed + 1))) : 0.f;
    const float end = paint_lane(m, a, strip, segments, threshold);
    if (segments.empty())
        return false;
    // A deeply buried guide stub is not a follicle. Discard its hidden
    // prefix up to a measured, shallow emergence instead of dragging an
    // arbitrary internal point through the head or losing the visible tail.
    float start = 0.f;
    if (a.explicit_head) {
        const auto &h = *a.explicit_head;
        const float reach = .65f * a.cranial.skull_radius;
        for (const auto &seg : segments) {
            const auto p = position(a, {seg.face, seg.start});
            const auto dir = unit(p - a.cranial.head_center);
            const auto skin = ray_cast(h.mesh, h.bvh, p + dir * reach, dir * -1.f, reach);
            if (!skin || dot(dir, skin->normal) <= .25f ||
                dot(skin->position - p, skin->normal) <= a.frame.scene_mm(18.f))
                break;
            start = seg.station + seg.length;
        }
    }
    const float arc = end - start;
    if (!(arc > 2.f * mm))
        return false;
    auto &c = out.curve;
    c.density_key = random01(seed + 2);
    c.flyaway_key = random01(seed + 3);
    c.source_component = c.attachment_component = a.faces[segments.front().face].component;
    c.feather_tip = 1;
    c.scalp_gather_end = out.fiber.gather = 2;
    auto &points = out.fiber.points;
    const auto limit = std::clamp(o.points_per_curve, 4u, precision_detail::max_curve_controls);
    const unsigned n = unsigned(std::clamp(std::ceil(arc / (5.f * mm)), 4.f, float(limit)));
    // Stagger stations on neighboring fibers. Identical tessellation across
    // a wide card otherwise creates parallel bands of coincident controls.
    const float phase = .94f * (random01(seed + 5) - .5f);
    const float bias = std::clamp(1.f - (n - 1) * 6.f * mm / arc, 0.f, .55f);
    points.resize(n);
    const float radius = o.root_radius_mm * (.84f + .30f * random01(seed + 4));
    std::size_t k = 0;
    for (unsigned j = 0; j < n; ++j) {
        const float x = (float(j) + (j && j + 1 < n ? phase : 0.f)) / (n - 1);
        const float t = x * (1.f - bias * (1.f - x)), s = start + t * arc;
        while (k + 1 < segments.size() && s >= segments[k + 1].station)
            ++k;
        const auto &seg = segments[k];
        const float f = std::clamp((s - seg.station) / seg.length, 0.f, 1.f);
        const SurfaceRef ref{seg.face, mix(seg.start, seg.end, f)};
        auto p = position(a, ref);
        if (j)
            p = seat_strip_point(a, p, (std::max(.55f, o.head_clearance_mm) + radius) * mm);
        points[j] = {{p, a.faces[seg.face].normal, ref}, mm * std::lerp(radius, o.tip_radius_mm, t * t), 1.f, t};
    }
    return true;
}

// Preserve the source patch, but subdivide long edges before seating. A
// chord joining two exterior corners of a wide quad can still bury its
// middle. Only materialize children actually supporting a follicle.
void pin_strip_fibers(SourceAnalysis &a, const SolveOptions &o, std::vector<StripFiber> &fibers) {
    auto &scalp = a.scalp;
    const float margin = a.frame.canonical_mm(std::max(.7f, o.root_radius_mm + .35f));
    const float edge_limit = std::sqrt(4.f * margin * a.cranial.skull_radius);
    std::unordered_map<std::uint64_t, FaceId> patches;
    for (auto &lane : fibers) {
        auto &root = lane.fiber.points.front().sample;
        auto &pin = lane.curve.pin;
        const auto t = a.mesh.triangles[root.support.face];
        const auto &v = a.mesh.vertices;
        std::array<Vec3f, 3> corners{v[t[0]], v[t[1]], v[t[2]]};
        auto w = root.support.barycentric;
        auto key = std::uint64_t(root.support.face);
        float edge = std::max({length(corners[0] - corners[1]), length(corners[1] - corners[2]),
                               length(corners[2] - corners[0])});
        // Two bits per level. The original face determines the depth.
        for (int depth = 0; depth < 8 && edge > edge_limit; ++depth, edge *= .5f) {
            const int k = w.x >= .5f ? 0 : w.y >= .5f ? 1 : w.z >= .5f ? 2 : 3;
            key |= std::uint64_t(k) << (32 + 2 * depth);
            if (k == 3) {
                const auto c = corners;
                for (int j = 0; j < 3; ++j)
                    corners[j] = (c[(j + 1) % 3] + c[(j + 2) % 3]) * .5f;
                w = Vec3f{1, 1, 1} - w * 2.f;
            } else {
                const auto origin = corners[k];
                for (auto &p : corners)
                    p = (p + origin) * .5f;
                w = w * 2.f - Vec3f{float(k == 0), float(k == 1), float(k == 2)};
            }
        }
        const auto [it, fresh] = patches.try_emplace(key, FaceId(patches.size()));
        if (fresh) {
            const auto first = VertexId(scalp.mesh.vertices.size());
            scalp.mesh.triangles.push_back({first, first + 1, first + 2});
            for (auto p : corners)
                scalp.mesh.vertices.push_back(seat_strip_point(a, p, margin));
        }
        pin.triangle = it->second;
        pin.barycentric = w * (1.f / (w.x + w.y + w.z));
        root.position = scalp_pin_position(scalp, pin);
        // A radial card can collapse onto a single contact during seating.
        // Never feed a zero-length gather or shaft to arc-length binding.
        auto &points = lane.fiber.points;
        std::size_t kept = 1;
        for (std::size_t i = 1; i < points.size(); ++i)
            if (length(points[i].sample.position - points[kept - 1].sample.position) >= a.frame.canonical_mm(.001f))
                points[kept++] = points[i];
        points.resize(kept);
        if (points.size() >= 4)
            bind_fiber(a, o, lane.curve, lane.fiber, gather_fraction(lane.fiber));
    }
    // Material UVs can overlap; motion binding requires a separate atlas.
    const auto columns = unsigned(std::ceil(std::sqrt(double(patches.size()))));
    for (unsigned id = 0; id < patches.size(); ++id) {
        for (int k = 0; k < 3; ++k)
            scalp.vertex_uv.push_back({(id % columns + (k == 1 ? .95f : .05f)) / columns,
                                       (id / columns + (k == 2 ? .95f : .05f)) / columns});
    }
    for (auto &lane : fibers) {
        auto &pin = lane.curve.pin;
        pin.uv = scalp_pin_uv(scalp, pin.triangle, pin.barycentric);
    }
}
} // namespace

GroomDraft root_hair_strips(const MeshView &m, SourceAnalysis &a, FlowAndFeatures &f, const SolveOptions &o) {
    root_diagnostics = {};
    const auto n = a.strips.size();
    const auto start_time = RootClock::now();
    f.features.resize(n);
    std::vector<double> prefix(n);
    std::vector<std::uint8_t> reverse(n);
    double total = 0.;
    for (std::size_t i = 0; i < n; ++i) {
        const auto &strip = a.strips[i];
        f.features[i].representative = strip.facets.front().face;
        f.features[i].component = a.faces[f.features[i].representative].component;
        const auto proximity = [&](Vec3f p) {
            const float r = a.cranial.skull_radius;
            const auto hit = project_open_head(a, p, r);
            const float distance = hit ? hit->distance : std::abs(length(p - a.cranial.head_center) - r);
            return distance - .65f * p.z;
        };
        reverse[i] = proximity(strip.ends[1]) < proximity(strip.ends[0]);
        // Weight the density budget by painted area, not transparent atlas
        // padding. Integrate in original material UVs, before axis swapping.
        double area = strip.area;
        if (strip.mask) {
            area = 0.;
            for (const auto &facet : strip.facets) {
                const auto *uv = m.triangle_uv.data() + 6ull * facet.face;
                float mass = 0.f;
                for (unsigned k = 0; k < 32; ++k) {
                    const float v = std::sqrt((k + .5f) / 32.f), u = std::fmod(.5f + k * .618034f, 1.f);
                    mass += sample_opacity(*strip.mask, {std::lerp(uv[0], std::lerp(uv[2], uv[4], u), v),
                                                         std::lerp(uv[1], std::lerp(uv[3], uv[5], u), v)});
                }
                area += .5 * a.faces[facet.face].twice_area * mass / 32.;
            }
            // A sub-texel wisp can miss every quadrature point. Let the
            // full lane test decide rather than discarding the whole chart.
            area = std::max(area, .001 * strip.area);
        }
        total += std::sqrt(area);
        prefix[i] = total;
    }
    const auto budget = o.render_budget();
    std::vector<StripFiber> fibers(budget);
    parallel_ranges(budget, o.thread_count, 64, [&](auto first, auto last) {
        std::vector<LaneSegment> segments;
        for (auto j = first; j < last; ++j) {
            const auto seed = hash32(o.seed + unsigned(j));
            const double draw = (j + .5) * total / budget;
            const auto i = std::size_t(std::lower_bound(prefix.begin(), prefix.end(), draw) - prefix.begin());
            const auto &strip = a.strips[i];
            if (!(strip.peak_alpha > 0.f))
                continue;
            const auto start = i ? prefix[i - 1] : 0.;
            const float phase = float((draw - start) / (prefix[i] - start));
            auto &lane = fibers[j];
            for (unsigned attempt = 0; attempt < (strip.mask ? 24u : 6u); ++attempt) {
                const auto u = std::lerp(strip.left, strip.right, attempt ? random01(seed + 8 + attempt) : phase);
                if (sample_strip(m, a, o, strip, u, reverse[i], seed, segments, lane)) {
                    lane.curve.feature = FeatureId(i);
                    break;
                }
            }
        }
    });
    std::erase_if(fibers, [](const StripFiber &s) { return s.fiber.points.empty(); });
    if (fibers.empty())
        throw SolveError(MTG_NO_GROOM, "No connected painted hair-card lanes");
    pin_strip_fibers(a, o, fibers);
    std::erase_if(fibers, [](const StripFiber &s) { return s.fiber.points.size() < 4; });
    if (fibers.empty())
        throw SolveError(MTG_NO_GROOM, "No distinct hair-card controls after head seating");
    GroomDraft d;
    d.postpass.candidates_synthesized = budget;
    d.postpass.candidates_surviving_rooting = fibers.size();
    d.rejected_candidate_curves = budget - std::uint32_t(fibers.size());
    const auto emit = [&](const StripFiber &lane, DraftCurve c) {
        const auto &points = lane.fiber.points;
        if (d.points.size() + points.size() > INT32_MAX)
            throw SolveError(MTG_LIMIT_EXCEEDED, "Strip controls exceed signed output domain");
        c.points = {std::uint32_t(d.points.size()), std::uint32_t(points.size())};
        d.points.insert(d.points.end(), points.begin(), points.end());
        d.curves.push_back(c);
    };
    d.curves.reserve(fibers.size() + fibers.size() / 24 + n);
    const auto point_count = std::accumulate(fibers.begin(), fibers.end(), std::uint64_t(0),
        [](auto size, const auto &lane) { return size + lane.fiber.points.size(); });
    if (point_count > INT32_MAX)
        throw SolveError(MTG_LIMIT_EXCEEDED, "Strip controls exceed signed output domain");
    d.points.reserve(std::size_t(point_count + point_count / 20));
    unsigned locks = 0, active = 1;
    for (std::size_t i = 1; i < fibers.size(); ++i)
        active += fibers[i - 1].curve.feature != fibers[i].curve.feature;
    const unsigned lock_count = std::min(active, o.max_macro_locks);
    for (std::size_t i = 0; i < fibers.size();) {
        auto end = i + 1;
        while (end < fibers.size() && end - i < 24 && fibers[end].curve.feature == fibers[i].curve.feature)
            ++end;
        const auto &master = fibers[(i + end) / 2];
        auto guide = master.curve;
        guide.kind = CurveKind::macro_guide;
        guide.guide_curve_index = CurveId(d.guide_curve_count++);
        if (!i || fibers[i - 1].curve.feature != guide.feature)
            ++locks;
        guide.lock_id = LockId(std::uint64_t(locks - 1) * lock_count / active);
        emit(master, guide);
        for (; i < end; ++i) {
            fibers[i].curve.guide_curve_index = guide.guide_curve_index;
            fibers[i].curve.lock_id = guide.lock_id;
        }
    }
    for (const auto &lane : fibers)
        emit(lane, lane.curve);
    root_diagnostics.streams_ms = root_elapsed(start_time);
    d.postpass.root_groom_ms = root_diagnostics.streams_ms;
    return d;
}

} // namespace mtg
