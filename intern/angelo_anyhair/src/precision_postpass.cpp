#if defined(_MSC_VER) && !defined(_CRT_SECURE_NO_WARNINGS)
#define _CRT_SECURE_NO_WARNINGS
#endif

#include <cmath> // INFINITY in groom_internal.hpp
#include <utility>

#include "precision_internal.hpp"
#include "geodesic_internal.hpp"
#include "explicit_root_support.hpp"

#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
#  include "gpu_surface_accel.hpp"
#  include <cstdio>
#  include <cstdlib>
#endif

#if defined(MTG_USE_TBB)
#  include <oneapi/tbb/parallel_for.h>
#  include <oneapi/tbb/task_arena.h>
#endif

namespace mtg {
using namespace precision_detail;

namespace {
struct TubePoint {
    Vec3f center;
    float radius;
};

TubePoint tube_mix(const TubePoint &a, const TubePoint &b, float t) {
    return {mix(a.center, b.center, t), std::lerp(a.radius, b.radius, t)};
}

using TubeSpan = std::array<TubePoint, 4>;

TubeSpan spline_span(std::span<const DraftPoint> path, unsigned span) {
    // Blossom the endpoint-clamped, uniform order-4 B-spline used for the
    // Blender curves. The same positive weights interpolate point radii.
    TubeSpan controls, bezier;
    for (unsigned j = 0; j < 4; ++j)
        controls[j] = {path[span + j].sample.position, path[span + j].radius};
    const auto knot = [last = int(path.size()) - 3](int i) { return std::clamp(i - 3, 0, last); };
    for (int end = 0; end < 4; ++end) {
        auto work = controls;
        for (int r = 1; r < 4; ++r) {
            const int u = int(span) + (r > 3 - end);
            for (int j = 3; j >= r; --j) {
                const int k = int(span) + j;
                const auto lo = knot(k), hi = knot(k + 4 - r);
                work[j] = tube_mix(work[j - 1], work[j], float(u - lo) / float(hi - lo));
            }
        }
        bezier[end] = work.back();
    }
    return bezier;
}

struct SpanContact {
    Vec3f offset{};
    float station{};
};

// The convex hull of the position/radius control pairs bounds the entire
// swept tube. A clear enclosing ball certifies the interval; subdivision
// tightens the bound near the head without relying on fixed sample spacing.
bool certify_span(const SourceAnalysis &a, const TubeSpan &span, float padding,
                  float from, float to, unsigned depth, SpanContact &contact) {
    const auto ab = tube_mix(span[0], span[1], .5f), bc = tube_mix(span[1], span[2], .5f),
               cd = tube_mix(span[2], span[3], .5f);
    const auto left = tube_mix(ab, bc, .5f), right = tube_mix(bc, cd, .5f);
    const auto middle = tube_mix(left, right, .5f);
    float extent = 0.f;
    for (const auto &point : span)
        extent = std::max(extent, length(point.center - middle.center) + point.radius);
    const auto status = test_explicit_head_band(a, middle.center, extent + padding, middle.radius + padding);
    if (status == HeadBandStatus::clear)
        return true;
    const float station = (from + to) * .5f;
    if (depth == 0 || status == HeadBandStatus::inside_or_touching) {
        const float radius = depth == 0 ? extent : middle.radius;
        contact = {head_clearance_offset(a, middle.center, radius + 4.f * padding), station};
        return false;
    }
    return certify_span(a, {span[0], ab, left, middle}, padding, from, station, depth - 1, contact) &&
           certify_span(a, {middle, right, cd, span[3]}, padding, station, to, depth - 1, contact);
}

enum class TubeClearance { clear, adjusted, trimmed, blocked_pin, no_clear_prefix };

TubeClearance clear_curve_tube(const SourceAnalysis &a, const SolveOptions &o, std::span<DraftPoint> path,
                               std::vector<Vec3f> &offsets, std::vector<unsigned> &votes, unsigned &kept) {
    const float mm = a.frame.canonical_mm(1.f);
    // Leave room for recomputing point zero from world-space float scalp
    // vertices and for interpolation in Blender after the native solve.
    const float padding = .055f * mm;
    if (!explicit_head_clear(a, path.front().sample.position, path.front().radius + padding))
        return TubeClearance::blocked_pin;
    const float settle = std::max(o.head_clearance_mm, .35f) * mm;
    for (unsigned pass = 0; pass <= 12; ++pass) {
        offsets.assign(path.size(), {});
        votes.assign(path.size(), 0);
        bool clear = true;
        for (unsigned i = 0; i + 3 < path.size(); ++i) {
            SpanContact contact;
            if (certify_span(a, spline_span(path, i), padding, 0.f, 1.f, 9, contact))
                continue;
            clear = false;
            const float mag = length(contact.offset);
            if (mag <= 0.f)
                continue;
            auto move = contact.offset * (1.f + settle / mag);
            if (i == 0) {
                // The root's basis weight is (1-t)^3 on the first span.
                const float t = 1.f - contact.station;
                move = move * (1.f / std::max(.12f, 1.f - t * t * t));
            }
            for (unsigned j = std::max(1u, i); j <= i + 3; ++j) {
                offsets[j] = offsets[j] + move;
                ++votes[j];
            }
        }
        if (clear)
            return pass ? TubeClearance::adjusted : TubeClearance::clear;
        if (pass == 12)
            break;
        for (unsigned j = 1; j < path.size(); ++j)
            if (votes[j])
                offsets[j] = offsets[j] * (1.f / votes[j]);
        for (unsigned j = 1; j < path.size(); ++j) {
            auto move = offsets[j];
            if (!votes[j])
                move = (offsets[j - 1] + offsets[std::min<unsigned>(j + 1, unsigned(path.size() - 1))]) * .35f;
            path[j].sample.position = path[j].sample.position + move;
        }
    }
    // Adjacent contact corrections can cancel where the head crosses a lock.
    // Resolve the remaining contacts sequentially and check them again.
    for (unsigned sweep = 0; sweep < 10; ++sweep) {
        bool clear = true;
        for (unsigned span = 0; span + 3 < path.size(); ++span) {
            SpanContact contact;
            if (certify_span(a, spline_span(path, span), padding, 0.f, 1.f, 9, contact))
                continue;
            clear = false;
            const float distance = length(contact.offset);
            if (distance <= 0.f)
                continue;
            const auto shift = contact.offset * (1.f + settle / distance);
            for (unsigned j = std::max(1u, span); j <= span + 3; ++j)
                path[j].sample.position = path[j].sample.position + shift;
        }
        if (clear)
            return TubeClearance::adjusted;
    }

    // Keep the longest safe prefix when the distal geometry cannot be seated.
    // Removing a tail changes the final knot spans, so certify the clamped
    // prefix again before using it. Point zero stays at its original pin.
    const float tip_radius = path.back().radius;
    for (unsigned size = unsigned(path.size()) - 1; size >= 4; --size) {
        auto prefix = path.first(size);
        prefix.back().radius = std::min(prefix.back().radius, tip_radius);
        bool clear = true;
        for (unsigned span = 0; span + 3 < size; ++span) {
            SpanContact contact;
            if (!certify_span(a, spline_span(prefix, span), padding, 0.f, 1.f, 9, contact)) {
                clear = false;
                break;
            }
        }
        if (clear) {
            kept = size;
            prefix.back().stream_u = 1.f;
            return TubeClearance::trimmed;
        }
    }
    return TubeClearance::no_clear_prefix;
}

// Only the launch needs a face-filtered query. The ordinary sheet queries
// use the solver BVHs, including the full radius at nonlocal triangles.
struct LaunchPatch {
    SurfaceHit seat;
    std::vector<FaceId> faces;
    float seating_tolerance{};
    bool active() const { return seat.ref.face >= 0; }
};

float ball_box_gap2(Vec3f p, const Aabb &b) {
    const auto x = std::max({0.f, b.min.x - p.x, p.x - b.max.x});
    const auto y = std::max({0.f, b.min.y - p.y, p.y - b.max.y});
    const auto z = std::max({0.f, b.min.z - p.z, p.z - b.max.z});
    return x*x + y*y + z*z;
}

template <class Visit>
bool any_face_near(const TriangleBvh &bvh, Vec3f p, float radius, Visit visit) {
    if (bvh.nodes.empty())
        return false;
    const auto radius2 = radius * radius;
    std::array<std::uint32_t, 64> stack{0};
    unsigned size = 1;
    while (size) {
        const auto &node = bvh.nodes[stack[--size]];
        if (ball_box_gap2(p, node.bounds) > radius2)
            continue;
        if (node.count) {
            for (auto i = node.first; i < node.first + node.count; ++i)
                if (visit(bvh.primitives[i]))
                    return true;
        } else {
            stack[size++] = node.first;
            stack[size++] = node.first + 1;
        }
    }
    return false;
}

Vec3f face_normal(const CanonicalMesh &mesh, FaceId id) {
    const auto &t = mesh.triangles[id];
    return unit(cross(mesh.vertices[t[1]] - mesh.vertices[t[0]], mesh.vertices[t[2]] - mesh.vertices[t[0]]));
}

bool face_touches_ball(const CanonicalMesh &mesh, FaceId id, Vec3f center, float radius) {
    const auto &t = mesh.triangles[id];
    const std::array p{mesh.vertices[t[0]], mesh.vertices[t[1]], mesh.vertices[t[2]]};
    const auto n = face_normal(mesh, id);
    if (std::abs(local_sheet_side(center, p[0], n)) > radius)
        return false;
    bool interior = true;
    for (int k = 0; k < 3; ++k) {
        const auto edge = p[(k + 1) % 3] - p[k];
        const auto rel = center - p[k];
        const auto foot = rel - edge * std::clamp(dot(rel, edge) / dot(edge, edge), 0.f, 1.f);
        if (dot(foot, foot) <= radius * radius)
            return true;
        interior &= dot(cross(edge, rel), n) >= 0.f;
    }
    return interior;
}

bool shares_sheet_edge(const CanonicalMesh &mesh, FaceId a, FaceId b, bool split_uv_seams) {
    // The scalp chart duplicates geometric vertices at UV seams. Require an
    // oppositely directed edge, even when its endpoints have different IDs.
    const auto same_vertex = [&](VertexId a, VertexId b) {
        if (a == b)
            return true;
        if (!split_uv_seams)
            return false;
        const auto p = mesh.vertices[a], q = mesh.vertices[b];
        return p.x == q.x && p.y == q.y && p.z == q.z;
    };
    const auto &u = mesh.triangles[a], &v = mesh.triangles[b];
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j)
            if (same_vertex(u[i], v[(j + 1) % 3]) && same_vertex(u[(i + 1) % 3], v[j]))
                return true;
    return false;
}

LaunchPatch make_launch_patch(const CanonicalMesh &mesh, const TriangleBvh &bvh, const SurfaceHit &seat,
                              Vec3f root, float reach, float seating_tolerance, const ScalpSurface *scalp = nullptr) {
    LaunchPatch patch{seat, {seat.ref.face}, seating_tolerance};
    std::vector<FaceId> candidates;
    any_face_near(bvh, root, reach, [&](FaceId face) {
        if (face != seat.ref.face && (!scalp || scalp->face_binding[face].island ==
                                              scalp->face_binding[seat.ref.face].island) &&
            face_touches_ball(mesh, face, root, reach) && dot(face_normal(mesh, face), seat.normal) >= .75f)
            candidates.push_back(face);
        return false;
    });
    if (scalp) {
        // Chart vertex IDs may be split at a UV seam.
        for (std::size_t next = 0; next < patch.faces.size() && !candidates.empty(); ++next) {
            const auto face = patch.faces[next];
            const auto disconnected = std::remove_if(candidates.begin(), candidates.end(), [&](FaceId neighbor) {
                if (!shares_sheet_edge(mesh, face, neighbor, true))
                    return false;
                patch.faces.push_back(neighbor);
                return true;
            });
            candidates.erase(disconnected, candidates.end());
        }
    } else {
        // Index edges once instead of scanning the dense local head patch per face.
        const auto edge_key = [](VertexId a, VertexId b) {
            return (std::uint64_t(a) << 32) | std::uint32_t(b);
        };
        struct Edge {
            std::uint64_t key;
            std::size_t candidate;
        };
        std::vector<Edge> edges;
        edges.reserve(3 * candidates.size());
        for (std::size_t i = 0; i < candidates.size(); ++i) {
            const auto &t = mesh.triangles[candidates[i]];
            for (unsigned k = 0; k < 3; ++k)
                edges.push_back({edge_key(t[k], t[(k + 1) % 3]), i});
        }
        std::sort(edges.begin(), edges.end(), [](const Edge &a, const Edge &b) { return a.key < b.key; });
        for (std::size_t next = 0; next < patch.faces.size(); ++next) {
            const auto &t = mesh.triangles[patch.faces[next]];
            for (unsigned k = 0; k < 3; ++k) {
                const auto key = edge_key(t[(k + 1) % 3], t[k]);
                const auto edge = std::lower_bound(edges.begin(), edges.end(), key,
                    [](const Edge &entry, std::uint64_t target) { return entry.key < target; });
                if (edge == edges.end() || edge->key != key ||
                    (edge + 1 != edges.end() && (edge + 1)->key == key))
                    continue;
                auto &face = candidates[edge->candidate];
                if (face != invalid_id) {
                    patch.faces.push_back(face);
                    face = invalid_id;
                }
            }
        }
    }
    std::sort(patch.faces.begin(), patch.faces.end());
    return patch;
}

struct LaunchChecks {
    LaunchPatch scalp, head;
    Vec3f root;
    float length{}, padding{};
    ComponentId island{invalid_id};
};

struct LaunchState {
    bool scalp_departed{}, head_departed{};
    float travel{};
};

Vec2f inferred_neck_radii(const NeckFit &neck, float z, float extent) {
    const auto depth = neck.z_top - neck.z_bottom;
    const float lo = std::clamp((z - extent - neck.z_bottom) / depth, 0.f, 1.f);
    const float hi = std::clamp((z + extent - neck.z_bottom) / depth, 0.f, 1.f);
    const auto max_radius = [&](float bottom, float top) {
        return std::max(std::lerp(bottom, top, lo), std::lerp(bottom, top, hi));
    };
    return {max_radius(neck.bottom_radii_xy.x, neck.top_radii_xy.x),
            max_radius(neck.bottom_radii_xy.y, neck.top_radii_xy.y)};
}

bool clears_inferred_volume(const SourceAnalysis &a, Vec3f p, float extent) {
    const auto &fit = a.cranial;
    const auto d = p - fit.head_center;
    const auto r = fit.head_radii;
    const auto minimum_radius = std::min({r.x, r.y, r.z});
    // (||diag(1/r) d|| - 1) * min(r) is a lower bound on the outside distance.
    if ((length({d.x / r.x, d.y / r.y, d.z / r.z}) - 1.f) * minimum_radius <= extent)
        return false;
    if (!fit.neck || p.z - extent > fit.neck->z_top || p.z + extent < fit.neck->z_bottom)
        return true;
    const auto &neck = *fit.neck;
    const auto rxy = inferred_neck_radii(neck, p.z, extent);
    const auto radial = std::hypot((p.x - neck.center_xy.x) / rxy.x, (p.y - neck.center_xy.y) / rxy.y);
    return (radial - 1.f) * std::min(rxy.x, rxy.y) > extent;
}

bool outward_interval(const TubeSpan &span, Vec3f normal) {
    // Bernstein derivative controls bound the signed derivative everywhere.
    for (unsigned i = 1; i < span.size(); ++i)
        if (dot(span[i].center - span[i - 1].center, normal) <
            std::max(0.f, span[i].radius - span[i - 1].radius))
            return false;
    return dot(span.back().center - span.front().center, normal) > 0.f;
}

bool clears_other_faces(const CanonicalMesh &mesh, const TriangleBvh &bvh, const LaunchPatch &patch,
                        const LaunchChecks &checks, const TubeSpan &span, Vec3f center, float extent,
                        bool allow_contact) {
    if (!patch.active())
        return false;
    if (allow_contact && (local_sheet_side(span.front().center, patch.seat.position, patch.seat.normal) <
                           -patch.seating_tolerance || !outward_interval(span, patch.seat.normal)))
        return false;
    return !any_face_near(bvh, center, extent, [&](FaceId face) {
        if (!face_touches_ball(mesh, face, center, extent))
            return false;
        if (!std::binary_search(patch.faces.begin(), patch.faces.end(), face))
            return true;
        const auto normal = face_normal(mesh, face);
        const auto vertex = mesh.vertices[mesh.triangles[face][0]];
        const auto separated = std::all_of(span.begin(), span.end(), [&](const TubePoint &p) {
            return local_sheet_side(p.center, vertex, normal) > p.radius + checks.padding;
        });
        // The actual seat bounds burial. Neighboring tangent planes can lie
        // above that seat on a convex surface. Each touched face still needs
        // outward tube motion during launch or full-radius separation later.
        return !separated && (!allow_contact || !outward_interval(span, normal));
    });
}

std::pair<TubeSpan, TubeSpan> split_tube(const TubeSpan &span) {
    const auto a = tube_mix(span[0], span[1], .5f), b = tube_mix(span[1], span[2], .5f),
               c = tube_mix(span[2], span[3], .5f);
    const auto l = tube_mix(a, b, .5f), r = tube_mix(b, c, .5f), middle = tube_mix(l, r, .5f);
    return {{span[0], a, l, middle}, {middle, r, c, span[3]}};
}

bool clears_inferred_or_authored(const SourceAnalysis &a, const LaunchChecks &checks, Vec3f center, float extent) {
    if ((a.explicit_head && a.explicit_head->closed_oriented) || clears_inferred_volume(a, center, extent))
        return true;
    // Only supported exterior spans can supersede the inferred skull and neck.
    if (checks.scalp.active()) {
        const auto collar = .12f * a.cranial.skull_radius;
        if (extent < collar) {
            const auto hit = project_explicit_scalp(a.scalp, center, collar - extent,
                {checks.island, checks.scalp.seat.normal, .35f, 0.f});
            if (hit && hit->signed_side > extent)
                return true;
        }
    }
    if (!a.explicit_head)
        return false;
    if (open_head_exterior(a, center, extent))
        return true;
    // Beyond the local collar, a subset of an open head can still lie well
    // inside the fitted ellipsoid. Require the full head and the original
    // scalp island to agree on the same outward-facing foot. Both swept
    // sheet tests remain mandatory, including across holes and boundaries.
    if (!a.scalp.is_subset || !checks.head.active() || !checks.scalp.active())
        return false;
    const auto reach = authored_roof_reach * a.cranial.skull_radius - extent;
    if (reach <= extent)
        return false;
    const auto skin = project_open_head(a, center, reach);
    if (!skin || !open_head_normal_supported(a, *skin) ||
        local_sheet_side(center, skin->position, skin->normal) <= std::max(extent, .9f * skin->distance))
        return false;
    const auto foot = project_explicit_scalp(a.scalp, center, skin->distance + checks.padding,
        {checks.island, skin->normal, .90f, 0.f});
    return foot && foot->signed_side > extent && length(foot->position - skin->position) <= checks.padding;
}

struct AuthoredContact {
    Vec3f center{};
    float station{}, radius{};
    bool scalp{}, head{}, inferred{}, scalp_launch_pending{}, head_launch_pending{};
};

bool certify_authored_span(const SourceAnalysis &a, const LaunchChecks &checks, LaunchState &state,
                           const TubeSpan &span, unsigned depth, float from, float to, AuthoredContact *contact) {
    const auto [first, last] = split_tube(span);
    const auto middle = first.back();
    const auto center = middle.center;
    const auto radius = middle.radius + checks.padding;
    const auto station = (from + to) * .5f;
    float extent = radius;
    for (const auto &control : span)
        extent = std::max(extent, length(control.center - center) + control.radius + checks.padding);
    const bool scalp_clear = !explicit_scalp_sheet_intersects(a.scalp, center, center, extent) ||
        (state.scalp_departed && clears_other_faces(a.scalp.mesh, a.scalp.bvh, checks.scalp,
                                                    checks, span, center, extent, false));
    const bool closed_head = a.explicit_head && a.explicit_head->closed_oriented;
    const auto head_band = closed_head ? test_explicit_head_band(a, center, extent, radius) : HeadBandStatus::clear;
    const bool head_clear = (closed_head ? head_band == HeadBandStatus::clear
        : !open_head_sheet_intersects(a, center, center, extent)) ||
        (state.head_departed && checks.head.active() &&
         (!closed_head || explicit_head_clear(a, center, 0.f)) &&
         clears_other_faces(a.explicit_head->mesh, a.explicit_head->bvh, checks.head,
                            checks, span, center, extent, false));
    const bool scalp_pending = checks.scalp.active() && !state.scalp_departed;
    const bool head_pending = checks.head.active() && !state.head_departed;
    const auto arc_bound = length(span[1].center - span[0].center) +
                           length(span[2].center - span[1].center) + length(span[3].center - span[2].center);
    const bool in_launch_range = (scalp_pending || head_pending) && state.travel + arc_bound <= checks.length;
    const bool scalp_launch = !scalp_clear && scalp_pending && in_launch_range &&
        clears_other_faces(a.scalp.mesh, a.scalp.bvh, checks.scalp, checks, span, center, extent, true);
    const bool head_launch = !head_clear && head_pending && in_launch_range &&
        clears_other_faces(a.explicit_head->mesh, a.explicit_head->bvh, checks.head, checks, span, center, extent, true);
    const bool inferred_clear = scalp_launch || head_launch || clears_inferred_or_authored(a, checks, center, extent);
    if ((scalp_clear || scalp_launch) && (head_clear || head_launch) && inferred_clear) {
        const auto end = span.back();
        const auto end_radius = end.radius + checks.padding;
        const bool scalp_exit = scalp_launch && !explicit_scalp_sheet_intersects(a.scalp, end.center, end.center, end_radius);
        const bool head_exit = head_launch && explicit_head_clear(a, end.center, end_radius);
        // Split if an endpoint or midpoint first clears the actual tube. The
        // next interval then uses ordinary clearance, including these faces.
        const bool scalp_mid_exit = depth && scalp_launch && !scalp_exit &&
            !explicit_scalp_sheet_intersects(a.scalp, center, center, radius);
        const bool head_mid_exit = depth && head_launch && !head_exit &&
            (closed_head ? head_band != HeadBandStatus::inside_or_touching :
             !open_head_sheet_intersects(a, center, center, radius));
        if (!depth || !(scalp_exit || head_exit || scalp_mid_exit || head_mid_exit)) {
            state.scalp_departed |= scalp_clear || scalp_exit;
            state.head_departed |= head_clear || head_exit;
            state.travel += arc_bound;
            return true;
        }
    }

    // Away from launch, an actual midpoint collision can stop subdivision
    // early. Use this witness for correction rather than the larger hull ball.
    if (!scalp_pending && !head_pending) {
        const bool head_hit = !head_clear && (closed_head ? head_band == HeadBandStatus::inside_or_touching :
            (depth <= 7 && open_head_sheet_intersects(a, center, center, radius)));
        const bool scalp_hit = !scalp_clear && depth <= 7 && explicit_scalp_sheet_intersects(a.scalp, center, center, radius);
        const bool inferred_hit = !inferred_clear && depth <= 7 && !clears_inferred_or_authored(a, checks, center, radius);
        if (head_hit || scalp_hit || inferred_hit) {
            if (contact)
                *contact = {center, station, radius, scalp_hit, head_hit, inferred_hit};
            return false;
        }
    }
    if (!depth) {
        if (contact)
            *contact = {center, station, extent, !scalp_clear && !scalp_launch, !head_clear && !head_launch,
                        !inferred_clear, scalp_pending, head_pending};
        return false;
    }
    return certify_authored_span(a, checks, state, first, depth - 1, from, station, contact) &&
           certify_authored_span(a, checks, state, last, depth - 1, station, to, contact);
}

Vec3f sheet_clearance_offset(Vec3f point, Vec3f seat, Vec3f normal, float margin) {
    const auto delta = point - seat;
    const auto distance = length(delta);
    if (dot(delta, normal) < 0.f)
        return normal * margin - delta;
    return (distance > 1e-7f ? delta * (1.f / distance) : normal) * std::max(0.f, margin - distance);
}

Vec3f inferred_clearance_offset(const SourceAnalysis &a, Vec3f point, float margin, Vec3f outward) {
    const auto radial_offset = [margin](Vec3f delta, Vec3f r, Vec3f fallback) {
        const auto scaled_length = [r](Vec3f v) { return length({v.x / r.x, v.y / r.y, v.z / r.z}); };
        const auto current = scaled_length(delta);
        const auto target = 1.f + margin / std::min({r.x, r.y, r.z});
        if (current > 1e-6f)
            return delta * std::max(0.f, target / current - 1.f);
        const auto direction = length(fallback) > 1e-6f ? fallback : Vec3f{0.f, 0.f, 1.f};
        return direction * (target / scaled_length(direction)) - delta;
    };
    const auto &fit = a.cranial;
    const auto skull = radial_offset(point - fit.head_center, fit.head_radii, outward);
    const auto p = point + skull;
    if (!fit.neck || p.z - margin > fit.neck->z_top || p.z + margin < fit.neck->z_bottom)
        return skull;
    const auto &neck = *fit.neck;
    const auto r = inferred_neck_radii(neck, p.z, margin);
    auto lateral = Vec3f{outward.x, outward.y, 0.f};
    if (length(lateral) <= 1e-6f)
        lateral = {1.f, 0.f, 0.f};
    return skull + radial_offset({p.x - neck.center_xy.x, p.y - neck.center_xy.y, 0.f},
                                  {r.x, r.y, std::max(r.x, r.y)}, lateral);
}

Vec3f authored_clearance_offset(const SourceAnalysis &a, const AuthoredContact &contact, float settle,
                                float reach, Vec3f outward, Vec3f before) {
    const auto point = contact.center;
    const auto margin = contact.radius + settle;
    Vec3f move{};
    const auto propose = [&](Vec3f offset) {
        if (dot(offset, offset) > dot(move, move))
            move = offset;
    };
    if (contact.head) {
        if (a.explicit_head->closed_oriented) {
            propose(head_clearance_offset(a, point, margin));
        } else if (const auto hit = project_open_head(a, point, reach)) {
            // An open bust has no global inside. Prefer the known outward
            // side of a reliable face, otherwise the incoming curve's side.
            auto normal = hit->normal;
            if (!open_head_normal_supported(a, *hit) && dot(before - hit->position, normal) < 0.f)
                normal = normal * -1.f;
            propose(sheet_clearance_offset(point, hit->position, normal, margin));
        }
    }
    if (contact.scalp) {
        const auto hit = project_explicit_scalp(a.scalp, point, reach,
            {invalid_id, {}, -1.f, std::numeric_limits<float>::infinity(), false});
        if (hit)
            propose(sheet_clearance_offset(point, hit->position, hit->normal, margin));
    }
    if (contact.inferred)
        propose(inferred_clearance_offset(a, point, margin, outward));
    return move;
}

struct AuthoredClearance {
    TubeClearance result;
    bool invalid_pin{}, head_launch{};
};

AuthoredClearance clear_authored_tube(const SourceAnalysis &a, const DraftCurve &curve,
                                      std::span<DraftPoint> path, std::vector<Vec3f> &offsets,
                                      std::vector<unsigned> &votes, std::vector<LaunchState> &checkpoints,
                                      unsigned &kept) {
    const float mm = a.frame.canonical_mm(1.f), scene_mm = a.frame.scene_mm(1.f);
    LaunchChecks checks;
    checks.padding = .055f * mm;
    const auto gauge = path.front().radius + checks.padding;
    const auto pin_tolerance = std::min(.06f * scene_mm, .25f * gauge);
    checks.root = path.front().sample.position;
    float head_patch_reach = 0.f;
    if (a.scalp.is_explicit) {
        const auto face = curve.pin.triangle;
        const auto w = curve.pin.barycentric;
        const auto &scalp = a.scalp;
        if (face < 0 || std::size_t(face) >= scalp.face_binding.size() || !(w.x >= 0.f && w.y >= 0.f && w.z >= 0.f) ||
            std::abs(w.x + w.y + w.z - 1.f) > 1e-6f)
            return {TubeClearance::blocked_pin, true};
        checks.island = scalp.face_binding[face].island;
        checks.root = scalp_pin_position(scalp, curve.pin);
        if (!cranial_follicle(a, checks.root))
            return {TubeClearance::blocked_pin};
        const auto normal = face_normal(scalp.mesh, face);
        const auto verified = project_explicit_scalp(scalp, checks.root, .12f * mm,
            {checks.island, normal, .65f, pin_tolerance});
        if (!verified || verified->distance > .01f * mm)
            return {TubeClearance::blocked_pin, true};
        path.front().sample.position = checks.root;
        path.front().sample.outward = normal;
        const auto chord = length(path[1].sample.position - checks.root);
        checks.length = std::max(4.f * gauge, std::clamp(chord + gauge, 5.f * scene_mm, 7.f * scene_mm));
        checks.scalp = make_launch_patch(scalp.mesh, scalp.bvh, {{face, w}, checks.root, normal, 0.f},
                                         checks.root, checks.length + gauge, pin_tolerance, &scalp);
        if (!explicit_head_clear(a, checks.root, gauge)) {
            const auto &head = *a.explicit_head;
            // Asset fitting error is measured in scene units. Keep the scalp
            // pin check at its smaller numerical tolerance.
            const auto seating = head.closed_oriented ? std::max(2.2f * scene_mm, 2.5f * gauge) : pin_tolerance;
            const auto local = local_head_contact(a, curve.pin, seating + gauge, .70f);
            if (!local || (local->distance > seating && local->distance > gauge) ||
                local_sheet_side(checks.root, local->position, local->normal) < -seating)
                return {TubeClearance::blocked_pin};
            head_patch_reach = std::min(checks.length + gauge,
                std::max(2.5f * scene_mm + gauge, local->distance + 2.f * gauge));
            checks.head = make_launch_patch(head.mesh, head.bvh, *local, checks.root, head_patch_reach, seating);
        }
    } else {
        // An open sheet has no global inside test. Reject a pin already below
        // supported crown skin even when it lies outside the inferred skull.
        if (!explicit_head_clear(a, checks.root, gauge))
            return {TubeClearance::blocked_pin};
        const auto skin = project_open_crown(a, checks.root, 0.f);
        if (skin && open_head_normal_supported(a, *skin) && checks.root.z < skin->position.z)
            return {TubeClearance::blocked_pin};
    }

    const auto root_clear = [&](const CanonicalMesh &mesh, const TriangleBvh &bvh, const LaunchPatch &patch) {
        return !any_face_near(bvh, checks.root, gauge, [&](FaceId face) {
            return !std::binary_search(patch.faces.begin(), patch.faces.end(), face) &&
                   face_touches_ball(mesh, face, checks.root, gauge);
        });
    };
    if ((checks.scalp.active() && !root_clear(a.scalp.mesh, a.scalp.bvh, checks.scalp)) ||
        (checks.head.active() && !root_clear(a.explicit_head->mesh, a.explicit_head->bvh, checks.head)))
        return {TubeClearance::blocked_pin};

    const auto launch_normal = checks.scalp.active()
        ? unit(checks.scalp.seat.normal + (checks.head.active() ? checks.head.seat.normal : Vec3f{}))
        : path.front().sample.outward;
    const auto lift_launch = [&](const AuthoredContact &contact, unsigned pass) {
        const auto first = path[1].sample.position;
        const auto target = 1.45f * gauge + std::min(.75f, .2f * pass) * scene_mm;
        float shift = 0.f;
        const auto lift = [&](const LaunchPatch &patch) {
            const auto side = local_sheet_side(first, patch.seat.position, patch.seat.normal);
            shift = std::max(shift, (target - side) / dot(launch_normal, patch.seat.normal));
        };
        if (contact.scalp_launch_pending)
            lift(checks.scalp);
        if (contact.head_launch_pending)
            lift(checks.head);
        return launch_normal * shift;
    };

    // Collect one contact per affected span. The prefix must be certified in
    // order until both launches are over. After that, shaft spans are independent.
    constexpr unsigned max_passes = 6;
    const auto settle = std::max(3.f * checks.padding, .22f * scene_mm);
    const auto step_limit = std::max(3.f * scene_mm, 2.f * gauge);
    bool adjusted = false;
    for (unsigned pass = 0; pass <= max_passes; ++pass) {
        LaunchState state;
        bool clear = true, any_move = false, expanded = false;
        for (unsigned i = 0; i + 3 < path.size(); ++i) {
            AuthoredContact contact;
            const auto span = spline_span(path, i);
            if (certify_authored_span(a, checks, state, span, 11, 0.f, 1.f, &contact))
                continue;
            clear = false;
            if (pass == max_passes)
                break;
            const bool launch_pending = contact.scalp_launch_pending || contact.head_launch_pending;
            const auto launch_move = launch_pending ? lift_launch(contact, pass) : Vec3f{};
            const bool lifting = dot(launch_move, launch_move) > 0.f;
            if (contact.head_launch_pending && contact.head && head_patch_reach < checks.length + gauge &&
                length(contact.center - checks.root) + contact.radius > head_patch_reach) {
                const auto &head = *a.explicit_head;
                head_patch_reach = checks.length + gauge;
                checks.head = make_launch_patch(head.mesh, head.bvh, checks.head.seat, checks.root,
                                                head_patch_reach, checks.head.seating_tolerance);
                expanded = true;
                if (!lifting)
                    break;
            }
            const auto outward = path[i + 1].sample.outward;
            auto move = lifting ? launch_move : authored_clearance_offset(a, contact, settle,
                std::max(2.5f * scene_mm, contact.radius + settle), outward, span.front().center);
            if (!lifting && i == 0) {
                const auto u = 1.f - contact.station;
                move = move * (1.f / std::max(.16f, 1.f - u * u * u));
            }
            const auto distance = length(move);
            if (distance > 0.f) {
                move = move * std::min(1.f, step_limit / distance);
                if (!any_move) {
                    offsets.assign(path.size(), {});
                    votes.assign(path.size(), 0);
                    any_move = true;
                }
                if (lifting) {
                    // Lift the first free control and feather that correction
                    // into the next two. Keep the pin and its radius immutable.
                    constexpr std::array feather{1.f, .65f, .30f};
                    for (unsigned j = 1; j <= feather.size(); ++j) {
                        offsets[j] = offsets[j] + move * feather[j - 1];
                        ++votes[j];
                    }
                } else {
                    for (unsigned j = std::max(1u, i); j <= i + 3; ++j) {
                        offsets[j] = offsets[j] + move;
                        ++votes[j];
                    }
                }
            }
            if (launch_pending)
                break;
        }
        if (clear) {
            const bool scalp_pending = checks.scalp.active() && !state.scalp_departed;
            const bool head_pending = checks.head.active() && !state.head_departed;
            if (!scalp_pending && !head_pending)
                return {adjusted ? TubeClearance::adjusted : TubeClearance::clear, false, checks.head.active()};
            if (pass == max_passes)
                break;
            // A short fiber can satisfy the launch conditions to its tip and
            // still fail to emerge. Use the tip as the departure witness.
            const auto &tip = path.back();
            const AuthoredContact contact{tip.sample.position, 1.f, tip.radius + checks.padding,
                                          scalp_pending, head_pending};
            const auto move = authored_clearance_offset(a, contact, settle,
                std::max(2.5f * scene_mm, contact.radius + settle), launch_normal, checks.root);
            const auto distance = length(move);
            if (distance > 0.f) {
                const auto shift = move * std::min(1.f, step_limit / distance);
                for (unsigned j = 1; j < path.size(); ++j)
                    path[j].sample.position = path[j].sample.position + shift * (float(j) / float(path.size() - 1));
                adjusted = true;
                continue;
            }
        }
        if (!any_move) {
            if (expanded)
                continue;
            break;
        }
        for (unsigned j = 1; j < path.size(); ++j)
            if (votes[j])
                offsets[j] = offsets[j] * (1.f / votes[j]);
        for (unsigned j = 1; j < path.size(); ++j) {
            const auto after = std::min<unsigned>(j + 1, unsigned(path.size() - 1));
            const auto move = votes[j] ? offsets[j] : (offsets[j - 1] + offsets[after]) * .35f;
            path[j].sample.position = path[j].sample.position + move;
        }
        adjusted = true;
    }

    const auto tip_radius = path.back().radius;
    const auto minimum_keep = std::max(4u, curve.authored_shell_entry + 2);
    checkpoints.clear();
    for (auto size = unsigned(path.size()) - 1; size >= minimum_keep; --size) {
        auto prefix = path.first(size);
        prefix.back().radius = std::min(prefix.back().radius, tip_radius);
        // Span i uses controls [i, i+3] and unclamped knot values up to
        // i+3 (see spline_span). For i <= size-6 neither the right clamp
        // at size-3 nor the new tip radius changes the Bezier span.
        const auto stable_spans = size > 5 ? size - 5 : 0;
        if (checkpoints.empty()) {
            checkpoints.reserve(stable_spans + 1);
            LaunchState state;
            checkpoints.push_back(state);
            for (unsigned i = 0; i < stable_spans; ++i) {
                if (!certify_authored_span(a, checks, state, spline_span(prefix, i), 11, 0.f, 1.f, nullptr))
                    break;
                checkpoints.push_back(state);
            }
        }
        // A missing checkpoint means the unchanged prefix already failed.
        // Subsequent attempts only shorten that prefix. The radius edit above
        // still occurs in the same order as in a full scan.
        if (stable_spans >= checkpoints.size())
            continue;
        auto state = checkpoints[stable_spans];
        bool clear = true;
        for (unsigned i = stable_spans; i + 3 < size; ++i) {
            if (!certify_authored_span(a, checks, state, spline_span(prefix, i), 11, 0.f, 1.f, nullptr)) {
                clear = false;
                break;
            }
        }
        if (clear && (!checks.scalp.active() || state.scalp_departed) && (!checks.head.active() || state.head_departed)) {
            kept = size;
            prefix.back().stream_u = 1.f;
            return {TubeClearance::trimmed, false, checks.head.active()};
        }
    }
    return {TubeClearance::no_clear_prefix};
}

// The fitted cap is an open triangle sheet, not the ellipsoid used to fit it.
// Bound arc length between chord and control polygon. Only exempt a piece
// wholly inside the seating interval, and stop only on the lower arc bound.
struct InferredStem {
    const SourceAnalysis &a;
    const float mm = a.frame.canonical_mm(1);
    float lower{}, upper{};

    Vec3f normal(FaceId face) const {
        const auto &mesh = a.scalp.mesh;
        auto n = face_normal(mesh, face);
        const auto v = mesh.vertices[mesh.triangles[face][0]];
        return dot(n, v - a.cranial.head_center) < 0 ? n * -1.f : n;
    }
    bool span(const TubeSpan &s, unsigned depth = 0) {
        if (lower >= 25.f * mm)
            return true;
        float arc = 0, radius = 0;
        for (int i = 0; i < 4; ++i) {
            radius = std::max(radius, s[i].radius);
            if (i)
                arc += length(s[i].center - s[i - 1].center);
        }
        const float end = upper + arc;
        if (end > .05f * mm) {
            const auto [left, right] = split_tube(s);
            const auto mid = left.back().center;
            float extent = 0;
            for (const auto &p : s)
                extent = std::max(extent, length(p.center - mid));
            const float pad = .032f * mm * ease((end / mm - .05f) / .45f);
            // Subdivide to <=0.22 mm chords across the full 25 mm stem so under-rim
            // orthogonal triangle cones cannot slip between coarse midpoints.
            if (arc > .22f * mm || (lower >= .35f * mm && near_scalp(a.scalp, mid, extent + pad)) ||
                (lower < .35f * mm && extent > .004f * mm && near_scalp(a.scalp, mid, extent + .004f * mm))) {
                if (depth >= 18)
                    return false;
                return span(left, depth + 1) && span(right, depth + 1);
            }
            if (lower >= .42f * mm && near_scalp(a.scalp, mid, .028f * mm))
                return false;
            // A rim-clamped foot has no signed half-space outside the chart.
            // A normal projection into a triangle does, even after a rim exit.
            if (const auto foot = pin_to_scalp(a.scalp, mid, 26.f * mm)) {
                const auto delta = mid - scalp_pin_position(a.scalp, *foot);
                const auto n = normal(foot->triangle);
                const float h = dot(delta, n);
                if (h < .002f * mm && length(delta - n * h) < .015f * mm)
                    return false;
            }
        }
        lower += length(s.back().center - s.front().center);
        upper = end;
        return true;
    }
    bool clear(const DraftCurve &curve, std::span<const DraftPoint> path) {
        if (path.size() < 2 || unsigned(curve.pin.triangle) >= a.scalp.mesh.triangles.size() ||
            length(path.front().sample.position - scalp_pin_position(a.scalp, curve.pin)) > .005f * mm ||
            dot(path[1].sample.position - path[0].sample.position, normal(curve.pin.triangle)) <= 0)
            return false;
        lower = upper = 0;
        if (path.size() < 4) {
            for (unsigned i = 1; i < path.size(); ++i) {
                const TubePoint p{path[i - 1].sample.position, path[i - 1].radius};
                const TubePoint q{path[i].sample.position, path[i].radius};
                if (!span({p, tube_mix(p, q, 1.f / 3), tube_mix(p, q, 2.f / 3), q}))
                    return false;
            }
        } else {
            for (unsigned i = 0; i + 3 < path.size() && lower < 25.f * mm; ++i)
                if (!span(spline_span(path, i)))
                    return false;
        }
        return true;
    }
};
} // namespace

std::array<Vec3f, 4> guide_bezier_span(std::span<const DraftPoint> path, unsigned span) {
    const auto b = spline_span(path, span);
    return {b[0].center, b[1].center, b[2].center, b[3].center};
}

bool guide_tube_clear(const SourceAnalysis &a, const DraftCurve &curve, std::span<DraftPoint> path,
                      bool check_inferred) {
    if (!a.scalp.is_explicit && !a.explicit_head)
        return !check_inferred || InferredStem{a}.clear(curve, path);
    if (a.scalp.is_explicit && (!cranial_follicle(a, path.front().sample.position) ||
        !supported_lower_launch(a, path.first(curve.scalp_gather_end + 1))))
        return false;
    // Never commit a moved or shortened trial: its pin, launch, turn and
    // conflict certificates were computed for the unmodified spline.
    if (a.scalp.is_explicit || (a.explicit_head && !a.explicit_head->closed_oriented)) {
        std::vector<Vec3f> offsets;
        std::vector<unsigned> votes;
        std::vector<LaunchState> checkpoints;
        unsigned kept{};
        return clear_authored_tube(a, curve, path, offsets, votes, checkpoints, kept).result == TubeClearance::clear;
    }
    if (a.explicit_head) {
        const float padding = a.frame.canonical_mm(.055);
        if (!explicit_head_clear(a, path.front().sample.position, path.front().radius + padding))
            return false;
        SpanContact hit;
        for (unsigned i = 0; i + 3 < path.size(); ++i)
            if (!certify_span(a, spline_span(path, i), padding, 0.f, 1.f, 9, hit))
                return false;
    }
    return true;
}

void append_refinement_stats(std::ostream &json, const SourceAnalysis &a) {
    const auto quote_json = [](const std::string &value) {
        std::string out;
        out.reserve(value.size() + 2);
        out.push_back('"');
        for (const char c : value) {
            if (c == '"' || c == '\\')
                out.push_back('\\');
            out.push_back(c);
        }
        out.push_back('"');
        return out;
    };
    json << ",\"rejected_render_curves\":" << refine_diagnostics.rejected_render;
    if (a.scalp.is_explicit)
        json << ",\"explicit_scalp_surviving_pins\":" << refine_diagnostics.surviving_scalp_roots
             << ",\"explicit_scalp_invalid_pins\":" << refine_diagnostics.invalid_scalp_pins
             << ",\"explicit_scalp_head_contact_launches\":" << refine_diagnostics.contact_launches;
    json << ",\"refine_prepare_ms\":" << refine_diagnostics.prepare_ms
         << ",\"refine_fit_pass1_ms\":" << refine_diagnostics.fit_pass1_ms
         << ",\"refine_fit_pass2_ms\":" << refine_diagnostics.fit_pass2_ms
         << ",\"refine_fit_second_pass_count\":" << refine_diagnostics.fit_second_pass_count
         << ",\"refine_fit_pass1_points\":" << refine_diagnostics.fit_pass1_points
         << ",\"refine_comb_ms\":" << refine_diagnostics.comb_ms
         << ",\"refine_siblings_ms\":" << refine_diagnostics.siblings_ms
         << ",\"refine_silhouettes_ms\":" << refine_diagnostics.silhouettes_ms
         << ",\"refine_sampling_ms\":" << refine_diagnostics.sampling_ms
         << ",\"refine_reseat_pack_ms\":" << refine_diagnostics.reseat_pack_ms
         << ",\"head_spline_clearance_ms\":" << refine_diagnostics.clearance_ms
         << ",\"silhouette_curves_active\":" << refine_diagnostics.silhouette_curves_active
         << ",\"silhouette_iters_total\":" << refine_diagnostics.silhouette_iters_total
         << ",\"sampling_unresolved_count\":" << refine_diagnostics.sampling_unresolved_count
         << ",\"sampling_donor_candidates_checked\":" << refine_diagnostics.sampling_donor_candidates_checked
         << ",\"gpu_active\":" << (refine_diagnostics.gpu.active ? "true" : "false")
         << ",\"gpu_backend\":" << quote_json(refine_diagnostics.gpu.backend)
         << ",\"gpu_adapter\":" << quote_json(refine_diagnostics.gpu.adapter_name)
         << ",\"gpu_fallback_reason\":" << quote_json(refine_diagnostics.gpu.fallback_reason)
         << ",\"gpu_upload_ms\":" << refine_diagnostics.gpu.upload_ms
         << ",\"gpu_dispatch_ms\":" << refine_diagnostics.gpu.dispatch_ms
         << ",\"gpu_dispatches\":" << refine_diagnostics.gpu.dispatches
         << ",\"gpu_stages\":{\"fit_pass1_ms\":" << refine_diagnostics.gpu.fit_pass1_ms
         << ",\"fit_pass1_dispatches\":" << refine_diagnostics.gpu.fit_pass1_dispatches
         << ",\"silhouettes_ms\":" << refine_diagnostics.gpu.silhouettes_ms
         << ",\"silhouettes_dispatches\":" << refine_diagnostics.gpu.silhouettes_dispatches
         << ",\"reseat_pack_ms\":" << refine_diagnostics.gpu.reseat_pack_ms
         << ",\"reseat_pack_dispatches\":" << refine_diagnostics.gpu.reseat_pack_dispatches
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
         << ",\"settle_launches_ms\":" << refine_diagnostics.gpu.settle_launches_ms
         << ",\"settle_launches_dispatches\":" << refine_diagnostics.gpu.settle_launches_dispatches
#endif
         << ",\"root_streams_ms\":" << refine_diagnostics.gpu.root_streams_ms
         << ",\"root_streams_dispatches\":" << refine_diagnostics.gpu.root_streams_dispatches
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
         << ",\"root_refill_ms\":" << refine_diagnostics.gpu.root_refill_ms
         << ",\"root_refill_dispatches\":" << refine_diagnostics.gpu.root_refill_dispatches
#endif
         << '}';
    if (!a.explicit_head && !a.scalp.is_explicit)
        return;
    json << ",\"head_clearance_adjusted_curves\":" << refine_diagnostics.adjusted
         << ",\"head_clearance_trimmed_curves\":" << refine_diagnostics.trimmed
         << ",\"head_clearance_blocked_pins\":" << refine_diagnostics.blocked_roots
         << ",\"head_clearance_rejected_curves\":" << refine_diagnostics.rejected;
}

namespace {
struct RootedRefinement {
    const SourceAnalysis &a;
    const FlowAndFeatures &f;
    const GeodesicField &g;
    const SolveOptions &o;
    GroomDraft &d;
    const float mm = a.frame.canonical_mm(1.f);
    const std::size_t count = d.curves.size();
    static constexpr unsigned batch_size = 192;
    const std::size_t batch_count = (count + batch_size - 1) / batch_size;
    struct Batch {
        std::vector<DraftPoint> points;
        std::vector<IndexRange> spans;
        std::vector<unsigned> joins;
        bool spacing_dependent{};
    };
    struct SiblingKey {
        LockId lock;
        ComponentId component;
        bool operator==(const SiblingKey &) const = default;
    };
    struct SiblingHash {
        std::size_t operator()(SiblingKey p) const noexcept {
            return std::uint32_t(p.lock) * 0x9e3779b1u ^ std::uint32_t(p.component) * 0x85ebca6bu;
        }
    };
    struct Refit {
        std::vector<DraftPoint> path;
        unsigned join{}, silhouette_iters{};
    };
    std::vector<Batch> batches;
    std::vector<CrownDirections> reference;
    std::vector<Refit> extras;
    std::unordered_map<SiblingKey, std::vector<unsigned>, SiblingHash> siblings;
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    std::shared_ptr<GpuSurfaceAccel> gpu;
#endif
    Vec3f head{};
    bool has_plait{}, paired_tails{};
    double crown_ms{};
    float fit_spacing{};
    std::size_t points{};

    auto path_of(const DraftCurve &c) const { return std::span<const DraftPoint>(d.points).subspan(c.points.first, c.points.count); }
    bool keep_authored_path(const DraftCurve &c) const {
        return c.authored_shell_entry || (a.scalp.is_explicit && c.layer == MTG_LAYER_UNDERCOAT &&
            (c.kind == CurveKind::macro_guide || c.kind == CurveKind::conformal_undercoat));
    }
    auto fitted_path(std::size_t i) const {
        const auto &batch = batches[i / batch_size];
        const auto span = batch.spans[i % batch_size];
        return std::span<const DraftPoint>(batch.points).subspan(span.first, span.count);
    }
    auto fitted_join(std::size_t i) const { return batches[i / batch_size].joins[i % batch_size]; }
    auto final_path(std::size_t row) const {
        return extras[row].path.empty() ? fitted_path(row) : std::span<const DraftPoint>(extras[row].path);
    }
    auto final_join(std::size_t row) const { return extras[row].path.empty() ? fitted_join(row) : extras[row].join; }
    void fit_and_comb();
    void recover_siblings();
    bool polish_residual_angles(std::span<const DraftPoint>, unsigned, std::vector<DraftPoint> &, unsigned &, bool) const;
    void refine_silhouettes();
    void resolve_sampling();
    void align_families();
    void reseat_and_pack(bool head_groom);
    void clear_and_compact(bool head_groom);
};

// Interior geodesics and grafts can give hundreds of distal lanes the exact
// same proximal rail. Spread only that common trunk, using the observed shell
// of its own plait. Work before spline fitting so the usual bending, sampling
// and final collision checks still apply to every redistributed trajectory.
void spread_plait_trunks(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o, GroomDraft &d) {
    if (!d.tracked_plaits)
        return;
    const float r = a.cranial.skull_radius, pitch = .055f * r;
    std::unordered_map<CellKey, unsigned, CellHasher> density;
    const auto cell = [&](Vec3f p, FaceId plait) {
        auto key = cell_at(p, pitch, false);
        key.bank = plait;
        return key;
    };
    for (const auto &c : std::span(d.curves).first(d.guide_curve_count)) {
        // A mounted lobe already spans its own measured surface. It has no
        // hanging trunk to spread onto the neighboring bank of the weave.
        if (c.braid_bundle < 0 || f.relief_lobe(c.source_component))
            continue;
        const auto path = std::span(d.points).subspan(c.points.first, c.points.count);
        auto previous = cell(path[c.scalp_gather_end].sample.position, c.braid_bundle);
        for (auto j = c.scalp_gather_end + 1; j < path.size(); ++j) {
            const auto key = cell(path[j].sample.position, c.braid_bundle);
            if (key != previous)
                ++density[key];
            previous = key;
        }
    }
    const auto &counts = std::as_const(density);
    parallel_ranges(d.curves.size(), o.thread_count, 32, [&](auto first, auto last) {
        std::vector<Vec3f> offset, scratch;
        for (auto i = first; i < last; ++i) {
            const auto &c = d.curves[i];
            if (c.braid_bundle < 0 || f.relief_lobe(c.source_component) || c.authored_shell_entry || c.stem_routed)
                continue;
            const auto path = std::span(d.points).subspan(c.points.first, c.points.count);
            const auto &guide = d.curves[c.guide_curve_index];
            const auto phase = 2.f * std::numbers::pi_v<float> *
                (guide.flyaway_key + .05f * (c.flyaway_key - guide.flyaway_key));
            // One transverse offset per guide. Projection onto the local
            // shell supplies the lobe shape; never impose a helix or handedness.
            const auto axis = unit(path.back().sample.position - path[c.scalp_gather_end].sample.position);
            const auto u = unit(cross(axis, std::abs(axis.x) < .8f ? Vec3f{1, 0, 0} : Vec3f{0, 1, 0}));
            const auto shift = (u * std::cos(phase) + cross(axis, u) * std::sin(phase)) *
                (r * (.035f + .115f * guide.density_key));
            const SurfaceFilter own{{}, -1.f, invalid_id, c.braid_bundle, f.plait_by_face};
            const auto start = c.scalp_gather_end + 1;
            offset.assign(path.size(), {});
            bool shared = false;
            for (auto j = start; j + 1 < path.size(); ++j) {
                const auto p = path[j].sample.position;
                const auto it = counts.find(cell(p, c.braid_bundle));
                if (it == counts.end() || it->second < 10)
                    continue;
                const auto wall = nearest_exterior(a, p + shift, .12f * r, own);
                if (!wall || length(wall->position - p) > .27f * r || crosses_cavity(a, p, wall->position))
                    continue;
                const auto seat = wall->position - wall->normal * (.012f * r);
                const float taper = ease((1.f - path[j].stream_u) / .26f);
                offset[j] = (seat - p) * (taper * ease(float(it->second - 9) / 32.f));
                shared = true;
            }
            if (!shared)
                continue;
            scratch = offset;
            for (int pass = 0; pass < 6; ++pass) {
                for (auto j = start; j + 1 < path.size(); ++j)
                    scratch[j] = mix(offset[j], mix(offset[j - 1], offset[j + 1], .5f), .65f);
                scratch.swap(offset);
            }
            // Bound the offset gradient from both fixed ends. This preserves
            // forward motion even across very short remeshed hinge segments.
            const auto limit = [&](std::size_t j, std::size_t k) {
                const auto delta = offset[j] - offset[k];
                const float cap = .31f * length(path[j].sample.position - path[k].sample.position);
                if (length(delta) > cap)
                    offset[j] = offset[k] + unit(delta) * cap;
            };
            for (auto j = start; j + 1 < path.size(); ++j)
                limit(j, j - 1);
            for (auto j = path.size() - 1; j > start; --j)
                limit(j - 1, j);
            for (auto j = start; j + 1 < path.size(); ++j) {
                auto &sample = path[j].sample;
                const auto from = path[j - 1].sample.position, to = path[j + 1].sample.position;
                if (length(offset[j]) < .002f * r)
                    continue;
                const auto q = sample.position + offset[j];
                const auto wall = nearest_exterior(a, q, .065f * r, own);
                if (!wall)
                    continue;
                const auto move = wall->position - q;
                const auto seated = q + move * std::max(0.f, 1.f - .018f * r / std::max(wall->distance, 1e-8f));
                if (open_head_edit_blocked(a, seated) || crosses_cavity(a, sample.position, seated) ||
                    crosses_part(a, sample.position, seated) || !scalp_approach_supported(a, from, seated) ||
                    !scalp_approach_supported(a, seated, to))
                    continue;
                sample = {seated, wall->normal, wall->ref};
            }
        }
    });
}

void RootedRefinement::fit_and_comb() {
    const auto prepare_start = PostpassClock::now();
    spread_plait_trunks(a, f, o, d);
#if defined(MTG_USE_TBB)
    oneapi::tbb::task_arena arena(o.thread_count ? int(o.thread_count) : oneapi::tbb::task_arena::automatic);
#endif
    const auto for_batches = [&](std::size_t count, const auto &run) {
#if defined(MTG_USE_TBB)
        arena.execute([&] { oneapi::tbb::parallel_for(std::size_t(0), count, run); });
#else
        parallel_ranges(count, o.thread_count, 1, [&](auto first, auto last) {
            for (auto j = first; j < last; ++j)
                run(j);
        });
#endif
    };
    const CrownContinuations downstream(a, f, d, true);
    const auto start = std::chrono::steady_clock::now();
    CrownFlow crown;
    // Macro guides supply the reference field before any parent is edited.
    // A separate bin per part bank prevents matching opposing launch arches.
    for (unsigned i = 0; i < d.guide_curve_count; ++i) {
        const auto &c = d.curves[i];
        if (keep_authored_path(c))
            continue;
        const auto path = path_of(c);
        for (unsigned j = c.scalp_gather_end; j + 1 < path.size() && j < c.scalp_gather_end + 12; ++j) {
            const auto &p = path[j].sample;
            if (raised_curve(f, c) || !crown_station(a, c, p.position))
                continue;
            const auto heading = unit(path[j + 1].sample.position - p.position);
            const auto axis = p.support.face >= 0 ? f.flow[p.support.face].tangent_axis : heading;
            if (dot(axis, heading) < .48f)
                continue;
            auto &w = crown[cell_at(p.position, 5.f * mm, a.parting.distance(p.position) >= 0.f)];
            if (w.count && (dot(w.tangent, heading) < .65f || dot(w.normal, p.outward) < .50f))
                continue;
            const float weight = 1.f / float(++w.count);
            w.position = mix(w.position, p.position, weight);
            w.tangent = unit(mix(w.tangent, heading, weight));
            w.normal = unit(mix(w.normal, p.outward, weight));
            w.lock = c.lock_id;
        }
    }
    reference.resize(count);
    for_batches(batch_count, [&](std::size_t batch) {
        const auto lo = batch * batch_size, hi = std::min(count, lo + batch_size);
        for (std::size_t i = lo; i < hi; ++i) {
            const auto &c = d.curves[i];
            const auto path = path_of(c);
            const auto &guide = d.curves[c.guide_curve_index];
            const auto master = path_of(guide);
            unsigned sample = 0;
            for (unsigned j = c.scalp_gather_end; j + 1 < path.size() && sample < reference[i].size(); ++j) {
                const auto &p = path[j];
                if (raised_curve(f, c) || !crown_station(a, c, p.sample.position))
                    continue;
                const auto axis = unit(path[j + 1].sample.position - p.sample.position);
                const auto at = at_stream(master, p.stream_u);
                Vec3f lock_axis{};
                if (length(at.sample.position - p.sample.position) <= 5.f * mm &&
                    a.parting.distance(at.sample.position) * a.parting.distance(p.sample.position) >= 0.f &&
                    dot(at.sample.outward, p.sample.outward) > .60f) {
                    const auto next = at_stream(master, std::min(1.f, p.stream_u + .027f));
                    const auto t = unit(next.sample.position - at.sample.position);
                    const auto face = p.sample.support.face;
                    if (face < 0 || dot(t, f.flow[face].tangent_axis) > .35f)
                        lock_axis = t;
                }
                auto hint = measured_flow(a, f, crown, c, p.sample, axis, lock_axis, mm);
                if (length(hint.direction) > .5f) {
                    hint.station = p.stream_u;
                    reference[i][sample++] = hint;
                }
            }
        }
    });
    crown_ms = refine_elapsed(start);
    batches.resize(batch_count);
    struct PendingFit {
        std::size_t row{};
        float pitch{};
        PreparedFit fit;
    };
    struct BatchWork {
        bool active{};
        std::vector<std::vector<DraftPoint>> row_outputs;
        std::vector<PendingFit> pending;
        std::size_t pending_count{}, pending_points{};
        std::vector<DraftPoint> continued;
        CurveRefiner refiner;
        BatchWork(const SourceAnalysis &a, const GeodesicField &g) : refiner(a, g) {}
    };
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    const bool gpu_fit_candidate = gpu && count >= 4096u && !a.scalp.is_explicit && gpu->supports_curve_fit();
#else
    constexpr bool gpu_fit_candidate = false;
#endif
    // 112 x 192 = 21,504 curves. Bound long-curve uploads separately.
    const std::size_t window_batches = gpu_fit_candidate ? 112u : 32u;
    std::vector<BatchWork> batch_work;
    batch_work.reserve(std::min(window_batches, batches.size()));
    while (batch_work.size() < std::min(window_batches, batches.size()))
        batch_work.emplace_back(a, g);
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    std::vector<std::size_t> batch_desc_base(batch_work.size() + 1), batch_pt_base(batch_work.size() + 1);
    std::vector<GpuFitPass1Desc> gpu_descs;
    std::vector<GpuFitPass1Result> gpu_results;
    std::vector<FitPass1Point> gpu_points;
    std::vector<Vec3f> gpu_positions;
#endif
    const auto finish_window = [&](std::span<BatchWork> slots, std::size_t base) {
        const auto width = slots.size();
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
        for (std::size_t b = 0; b < width; ++b) {
            batch_desc_base[b + 1] = batch_desc_base[b] + slots[b].pending_count;
            batch_pt_base[b + 1] = batch_pt_base[b] + slots[b].pending_points;
        }
        const auto total_pending = batch_desc_base[width];
        const auto total_pts = batch_pt_base[width];
        bool dispatched = false;
        if (total_pending) {
            gpu_descs.resize(total_pending);
            gpu_positions.resize(total_pts);
            // Reuse the high-water allocation. Each prepared curve already
            // has the shader layout, so packing is one contiguous copy.
            if (gpu_points.size() < total_pts)
                gpu_points.resize(total_pts);
            for_batches(width, [&](std::size_t b) {
                const auto &bw = slots[b];
                auto point = batch_pt_base[b];
                for (std::size_t k = 0; k < bw.pending_count; ++k) {
                    const auto &fit = bw.pending[k].fit;
                    gpu_descs[batch_desc_base[b] + k] = {
                        static_cast<std::uint32_t>(point), static_cast<std::uint32_t>(fit.authored.size()),
                        fit.pass1_pre_, (fit.pass1_ribbon_ ? 1u : 0u) | (fit.preserve_return_support ? 2u : 0u)};
                    std::copy(fit.authored.begin(), fit.authored.end(), gpu_points.data() + point);
                    point += fit.authored.size();
                }
            });
            dispatched = gpu->refine_fit_pass1_batch(
                gpu_descs, std::span(gpu_points).first(total_pts), gpu_positions, gpu_results);
            if (const char *v = std::getenv("MTG_GPU_VERBOSE"); v && v[0] == '1') {
                std::size_t cpu_fallbacks = 0;
                for (std::size_t k = 0; k < total_pending; ++k)
                    if (!dispatched || gpu_results[k].packed != 0u)
                        ++cpu_fallbacks;
                const auto gs = this->gpu->stats();
                std::fprintf(stderr, "[MTG-GPU] fit_pass1: curves=%zu cpu_fb=%zu ms=%.2f dispatches=%u\n",
                             total_pending, cpu_fallbacks, gs.fit_pass1_ms, gs.fit_pass1_dispatches);
                std::fflush(stderr);
            }
        }
#endif
        for_batches(width, [&](std::size_t slot) {
            auto &bw = slots[slot];
            if (!bw.active)
                return;
            const auto batch = base + slot;
            auto &out = batches[batch];
            out.points.clear();
            out.spans.resize(bw.row_outputs.size());
            out.points.reserve(bw.row_outputs.size() * 30);
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
            std::size_t k = 0;
#endif
            for (std::size_t row = 0; row < bw.row_outputs.size(); ++row) {
                const auto offset = out.points.size();
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
                if (k < bw.pending_count && bw.pending[k].row == row) {
                    auto &item = bw.pending[k];
                    const auto gi = batch_desc_base[slot] + k++;
                    auto &refine = bw.refiner;
                    refine.swap_prepared(item.fit);
                    if (!dispatched || gpu_results[gi].packed != 0u) {
                        refine.run_pass1_cpu();
                    } else {
                        const auto &desc = gpu_descs[gi];
                        refine.apply_pass1_positions(std::span(gpu_positions).subspan(desc.offset, desc.count));
                    }
                    out.joins[row] = refine.finish_pass1(d.curves[batch * batch_size + row], item.pitch, out.points);
                    refine.swap_prepared(item.fit);
                } else
#endif
                {
                    const auto &ready = bw.row_outputs[row];
                    out.points.insert(out.points.end(), ready.begin(), ready.end());
                }
                out.spans[row] = {std::uint32_t(offset), std::uint32_t(out.points.size() - offset)};
            }
        });
    };
    const auto parallel_fit = [&](float spacing) {
        for (std::size_t base = 0; base < batches.size(); base += window_batches) {
            const auto width = std::min(window_batches, batches.size() - base);
            for_batches(width, [&](std::size_t slot) {
                auto &bw = batch_work[slot];
                const auto batch = base + slot;
                auto &out = batches[batch];
                bw.pending_count = bw.pending_points = 0;
                bw.active = out.spans.empty() || out.spacing_dependent;
                if (!bw.active)
                    return;
                const auto first = batch * batch_size, last = std::min(first + batch_size, count);
                bw.row_outputs.resize(last - first);
                for (auto &row : bw.row_outputs)
                    row.clear();
                out.joins.resize(last - first);
                if (gpu_fit_candidate)
                    bw.pending.reserve(last - first);
                auto &refine = bw.refiner;
                auto &continued = bw.continued;
                for (auto i = first; i < last; ++i) {
                    const std::size_t row = i - first;
                    const auto &c = d.curves[i];
                    auto path = path_of(c);
                    if (c.kind == CurveKind::conformal_undercoat || c.thin_tier || keep_authored_path(c)) {
                        bw.row_outputs[row].assign(path.begin(), path.end());
                        out.joins[row] = c.scalp_gather_end;
                        continue;
                    }
                    const bool fixed_pitch = c.braid_bundle >= 0 && f.relief_lobe(c.source_component);
                    if (fixed_pitch && !out.spans.empty()) {
                        // Even in a mixed batch these rows already used the 5 mm cap.
                        const auto prior = fitted_path(i);
                        bw.row_outputs[row].assign(prior.begin(), prior.end());
                        continue;
                    }
                    const float radius = a.cranial.skull_radius;
                    const auto tip = path.back().sample.position;
                    const float crown_floor = a.cranial.head_center.z + .40f * radius;
                    if (!raised_curve(f, c) && c.braid_bundle < 0 && c.updo_region < 0 && tip.z > crown_floor) {
                        float arc = 0.f;
                        for (unsigned j = 1; j < path.size(); ++j)
                            arc += length(path[j].sample.position - path[j - 1].sample.position);
                        const auto &part = a.parting;
                        const bool return_to_part = part.split() && on_part(a, tip) &&
                            std::abs(part.distance(tip)) < 8.f * mm &&
                            std::abs(part.distance(path[path.size() - 2].sample.position)) > std::abs(part.distance(tip));
                        const auto anterior = part.split() ? part.knots.back() : CrownPartKnot{};
                        const bool fringe_junction = part.split() &&
                            length(tip - Vec3f{anterior.x, anterior.y, anterior.z}) < .47f * radius;
                        if (arc < (return_to_part ? 1.6f : 1.36f) * radius) {
                            const unsigned join = c.scalp_gather_end;
                            const auto stitch = [&](unsigned last, Vec3f advance, bool resume_bank) {
                                const auto &seat = path[last];
                                const bool bank = part.distance(seat.sample.position) >= 0.f;
                                continued.assign(path.begin(), path.begin() + last + 1);
                                return downstream.graft(continued, seat, advance, bank, seat.volume_depth,
                                                        path.front().radius, true, resume_bank);
                            };
                            bool attached = false;
                            for (unsigned j = unsigned(path.size() - 1); j > join && (!attached); --j) {
                                const auto &seat = path[j].sample;
                                if (!return_to_part && j + 6 < path.size())
                                    break;
                                const auto advance = unit(seat.position - path[j - 2].sample.position);
                                if (!return_to_part || std::abs(part.distance(seat.position)) >=
                                    std::abs(part.distance(path[j - 2].sample.position)))
                                    attached = stitch(j, advance, return_to_part);
                            }
                            const bool short_bank = crown_station(a, c, tip) && arc < 1.06f * radius;
                            if (!attached && (return_to_part || fringe_junction || short_bank)) {
                                for (unsigned j = join; !attached && j < std::min(join + 6, unsigned(path.size() - 1)); ++j) {
                                    const auto &seat = path[j].sample;
                                    const auto side = std::copysign(1.f, part.distance(seat.position));
                                    const auto radial = fringe_junction ? Vec3f{.66f, .34f * side, -.62f} : Vec3f{-.10f, side, -.34f};
                                    const auto face = seat.support.face;
                                    const auto axis = face >= 0 ? f.flow[face].tangent_axis : Vec3f{};
                                    const auto forward = unit(mix(radial, axis, dot(radial, axis) > .2f ? .54f : 0.f));
                                    const auto bank_heading = unit(forward - seat.outward * dot(forward, seat.outward));
                                    attached = stitch(j, bank_heading, return_to_part || short_bank);
                                }
                            }
                            if (attached && geodesic_detail::assign_arc_stations(
                                    std::span(continued).subspan(join), path[join].stream_u, 1.f))
                                path = std::span<const DraftPoint>(continued);
                        }
                    }
                    const float pitch = fixed_pitch ? std::min(spacing, 5.f * mm) : spacing;
                    out.spacing_dependent |= !fixed_pitch;
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
                    if (gpu_fit_candidate) {
                        if (bw.pending_count == bw.pending.size())
                            bw.pending.emplace_back();
                        auto &item = bw.pending[bw.pending_count];
                        refine.swap_prepared(item.fit);
                        refine.prepare_pass1(c, path, reference[i]);
                        if (refine.pass1_size() > 384u) {
                            refine.run_pass1_cpu();
                            out.joins[row] = refine.finish_pass1(c, pitch, bw.row_outputs[row]);
                        } else {
                            item.row = row;
                            item.pitch = pitch;
                            ++bw.pending_count;
                            bw.pending_points += refine.pass1_size();
                        }
                        refine.swap_prepared(item.fit);
                        continue;
                    }
#endif
                    out.joins[row] = refine.run(c, path, pitch, reference[i], bw.row_outputs[row]);
                }
            });

            // Keep each structured upload at or below 120 MiB, including
            // unusually long strands. Split only at complete batch boundaries.
            constexpr std::size_t max_upload_points = 3u * 1024u * 1024u;
            for (std::size_t lo = 0; lo < width;) {
                auto hi = lo + 1;
                auto window_points = batch_work[lo].pending_points;
                while (hi < width && window_points + batch_work[hi].pending_points <= max_upload_points)
                    window_points += batch_work[hi++].pending_points;
                finish_window(std::span(batch_work).subspan(lo, hi - lo), base + lo);
                lo = hi;
            }
        }

        // Each batch is packed without gaps. Exclude the guide prefix,
        // including the partial batch straddling the first render curve.
        const auto first = d.guide_curve_count / batch_size;
        std::size_t total = 0;
        for (std::size_t i = first; i < batches.size(); ++i)
            total += batches[i].points.size();
        if (d.guide_curve_count < count)
            total -= batches[first].spans[d.guide_curve_count % batch_size].first;
        return total;
    };
    const auto parents = count - d.guide_curve_count;
    fit_spacing = std::min(24.f, 14.f + float(parents) / 9500.f) * mm;
    // Input arc / spacing is not a lower bound: run() trims returns, removes
    // repeated strokes and can erase controls. Only actual render counts can
    // trigger the coarser fit without penalizing an under-budget groom.
    refine_diagnostics.prepare_ms = refine_elapsed(prepare_start);
    const auto pass1_start = PostpassClock::now();
    if (a.scalp.is_explicit) {
        // Optical gauge and scene scale differ on oversized heads. Sample
        // a head diameter at the requested density, subject to the fit floor.
        const auto intervals = float(std::clamp(o.points_per_curve, 4u, max_curve_controls) - 1);
        fit_spacing = std::min(fit_spacing, std::max(3.5f * mm, 2.f * a.cranial.skull_radius / intervals));
    }
    points = parallel_fit(fit_spacing);
    refine_diagnostics.fit_pass1_ms = refine_elapsed(pass1_start);
    refine_diagnostics.fit_pass1_points = points;
    if (points > point_budget && parents * 2 < point_budget) {
        fit_spacing = 25.f * mm;
        const auto pass2_start = PostpassClock::now();
        points = parallel_fit(fit_spacing);
        refine_diagnostics.fit_pass2_ms = refine_elapsed(pass2_start);
        refine_diagnostics.fit_second_pass_count = 1;
    }
    // Release the prepared windows before constructing the comb field.
    batch_work.clear();
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    std::vector<FitPass1Point>().swap(gpu_points);
    std::vector<Vec3f>().swap(gpu_positions);
#endif
    // Rectify the small number of fitted shafts that still enter a locally
    // coherent sheet at an angle. The field is read-only during each edit.
    const auto comb_start = std::chrono::steady_clock::now();
    struct SheetDirection {
        FlowWitness witness;
        ComponentId component{invalid_id};
    };
    const float comb_pitch = 4.f * mm;
    const float comb_reach = 5.f * mm;
    std::vector<std::vector<Vec3f>> crown_anchors(batch_count);
    for_batches(batch_count, [&](std::size_t batch) {
        const auto &points = batches[batch].points;
        auto &anchors = crown_anchors[batch];
        anchors.reserve(points.size());
        for (const auto &point : points)
            anchors.push_back(point.sample.position);
    });
    for (unsigned sweep = 0; sweep < 4; ++sweep) {
        std::unordered_map<CellKey, std::array<SheetDirection, 3>, CellHasher> sheets;
        const auto field_key = [&](Vec3f p) { return cell_at(p, comb_pitch, a.parting.distance(p) >= 0.f); };
        for (std::size_t i = 0; i < count; ++i) {
            const auto &curve = d.curves[i];
            if (keep_authored_path(curve) || curve.stem_routed || curve.braid_bundle >= 0 ||
                length(curve.plume_width_axis) > .5f)
                continue;
            const auto path = fitted_path(i);
            const auto join = fitted_join(i);
            for (unsigned j = join; j + 1 < path.size() && j < join + 12; ++j) {
                const auto &p = path[j].sample;
                if (!crown_station(a, curve, p.position) || p.support.face < 0)
                    continue;
                const auto heading = unit(path[j + 1].sample.position - p.position);
                auto &modes = sheets[field_key(p.position)];
                const auto component = a.faces[p.support.face].component;
                for (auto &mode : modes) {
                    auto &w = mode.witness;
                    if (w.count && (mode.component != component || dot(w.normal, p.outward) < .69f ||
                        dot(w.tangent, heading) < .68f))
                        continue;
                    const float weight = 1.f / float(++w.count);
                    mode.component = component;
                    w.position = mix(w.position, p.position, weight);
                    w.normal = unit(mix(w.normal, p.outward, weight));
                    w.tangent = unit(mix(w.tangent, heading, weight));
                    break;
                }
            }
        }
        const auto &sheet_field = std::as_const(sheets);
        for_batches(batch_count, [&](std::size_t batch_index) {
            auto &batch = batches[batch_index];
            const auto first = batch_index * batch_size;
            CurveRefiner refiner(a, g);
            for (unsigned row = 0; row < batch.spans.size(); ++row) {
                const auto &curve = d.curves[first + row];
                if (keep_authored_path(curve) || curve.stem_routed || curve.braid_bundle >= 0 ||
                    length(curve.plume_width_axis) > .5f)
                    continue;
                const auto indices = batch.spans[row];
                auto path = std::span(batch.points).subspan(indices.first, indices.count);
                const auto join = batch.joins[row];
                const auto last = unsigned(path.size() - 1);
                std::array<Vec3f, max_curve_controls> correction{};
                std::array<float, max_curve_controls> weight{};
                bool turn = false;
                for (unsigned j = join; j < last && j < join + 12; ++j) {
                    auto &p = path[j].sample;
                    if (!crown_station(a, curve, p.position) || p.support.face < 0)
                        continue;
                    const auto along = path[j + 1].sample.position - p.position;
                    const auto heading = unit(along);
                    const auto intrinsic = f.flow[p.support.face].tangent_axis;
                    const auto component = a.faces[p.support.face].component;
                    const auto key = field_key(p.position);
                    Vec3f votes{}, normal{};
                    float mass = 0.f;
                    struct Vote { const FlowWitness *witness; float mass; };
                    std::array<Vote, 81> local_votes;
                    unsigned vote_count = 0;
                    // Look across cell boundaries. A witness has to occupy the
                    // same bank, physical support and compatible surface layer.
                    const auto gather_modes = [&](CellKey cell) {
                        const auto it = sheet_field.find(cell);
                        if (it == sheet_field.end())
                            return;
                        for (const auto &mode : it->second) {
                            const auto &w = mode.witness;
                            const float normal_agreement = dot(w.normal, p.outward);
                            if (w.count < 3 || mode.component != component || normal_agreement < .51f)
                                continue;
                            const auto reach = length(w.position - p.position) / comb_reach;
                            const auto align = dot(w.tangent, intrinsic);
                            if (reach >= 1.f || (dot(w.tangent, heading) < -.30f && align < .45f))
                                continue;
                            const float kernel = 1.f - reach;
                            const float value = kernel * kernel * float(w.count) * std::clamp(.76f + .55f * align, .28f, 1.3f);
                            local_votes[vote_count++] = {&w, value};
                            votes = votes + w.tangent * value;
                            mass += value;
                        }
                    };
                    for (int x = -1; x <= 1; ++x)
                        for (int y = -1; y <= 1; ++y)
                            for (int z = -1; z <= 1; ++z)
                                gather_modes({key.x + x, key.y + y, key.z + z, key.bank});
                    if (mass < 2.f || length(votes) < .48f * mass)
                        continue;
                    const auto consensus = unit(votes);
                    votes = {};
                    float supporting_mass = 0.f;
                    for (unsigned k = 0; k < vote_count; ++k) {
                        const auto &vote = local_votes[k];
                        if (dot(vote.witness->tangent, consensus) < .68f)
                            continue;
                        votes = votes + vote.witness->tangent * vote.mass;
                        normal = normal + vote.witness->normal * vote.mass;
                        supporting_mass += vote.mass;
                    }
                    const float clarity = length(votes);
                    if (supporting_mass < .61f * mass || clarity < 1.8f)
                        continue;
                    const auto direction = unit(votes);
                    p.outward = unit(mix(p.outward, unit(normal), .35f));
                    const float disagreement = dot(heading, direction);
                    if (disagreement > .95f || disagreement < -.65f)
                        continue;
                    const float confidence = std::clamp(clarity / 8.f, .25f, 1.f);
                    const auto desired = unit(mix(heading, direction, confidence));
                    correction[j] = desired * length(along) - along;
                    weight[j] = 4.f + 7.f * confidence;
                    turn = true;
                }
                if (!turn)
                    continue;
                // Solve for displacements of the whole run at once. Assigning
                // every heading independently trades one combed edge for an
                // elbow on the following edge.
                std::array<Vec3f, max_curve_controls> shift{}, position{};
                std::array<float, max_curve_controls> diagonal{}, lower{};
                const auto part_launch = a.parting.split() && on_part(a, path.front().sample.position) &&
                    std::abs(a.parting.distance(path.front().sample.position)) < 23.f * a.frame.scene_mm(1.f);
                for (unsigned j = 1; j < last; ++j) {
                    const float left = 2.5f + weight[j - 1], right = 2.5f + weight[j];
                    lower[j] = j > 1 ? -left / diagonal[j - 1] : 0.f;
                    diagonal[j] = (part_launch && j <= join ? 6.f : .53f) + left + right + lower[j] * left;
                    const auto pull = correction[j - 1] * weight[j - 1] - correction[j] * weight[j];
                    shift[j] = pull - shift[j - 1] * lower[j];
                }
                for (unsigned j = last; --j > 0;) {
                    shift[j] = (shift[j] + shift[j + 1] * (2.5f + weight[j])) * (1.f / diagonal[j]);
                }
                for (unsigned j = 1; j < last; ++j) {
                    const auto n = path[j].sample.outward;
                    const float normal = dot(n, shift[j]), side = part_launch && j <= join ? 2.3f : 5.f;
                    shift[j] = shift[j] + n * (std::clamp(normal, -side * mm, side * mm) - normal);
                }
                const float old_strain = curve_residual(path, join, mm);
                for (const auto blend : {1.f, .58f, .25f}) {
                    for (unsigned j = 0; j <= last; ++j) {
                        const float reach = part_launch && j <= join ? 3.f : 8.f;
                        const auto delta = shift[j] * (blend * std::min(1.f, reach * mm / std::max(1e-9f, length(shift[j]))));
                        position[j] = path[j].sample.position + delta;
                        const auto anchor = crown_anchors[batch_index][indices.first + j];
                        const auto total = position[j] - anchor;
                        if (length(total) > reach * mm)
                            position[j] = anchor + unit(total) * (reach * mm);
                    }
                    bool clear = true;
                    for (unsigned j = 0; j < last; ++j) {
                        const auto &seat = path[j + 1].sample;
                        if (length(position[j + 1] - seat.position) < .045f * mm &&
                            length(position[j] - path[j].sample.position) < .045f * mm)
                            continue;
                        const auto q = position[j + 1], p = position[j];
                        const auto authored = crown_anchors[batch_index][indices.first + j + 1];
                        const auto step = length(q - p);
                        if ((j >= join && (step < 2.005f * mm || step > 26.f * mm)) || step < .18f * mm ||
                            crosses_cavity(a, p, q) || crosses_part(a, authored, q) ||
                            open_head_edit_blocked(a, q) ||
                            (j >= join && !exterior_edit_supported(a, p, q, mm, false))) {
                            clear = false;
                            break;
                        }
                    }
                    if (!clear)
                        continue;
                    std::array<DraftPoint, max_curve_controls> candidate;
                    for (unsigned j = 0; j <= last; ++j) {
                        candidate[j] = path[j];
                        candidate[j].sample.position = position[j];
                    }
                    auto trial = std::span(candidate).first(path.size());
                    const float max_strain = std::max(1.f, old_strain + .008f);
                    const float strain = curve_residual(trial, join, mm);
                    if (strain > max_strain) {
                        if (strain > max_strain + .24f || blend < .5f)
                            continue;
                        refiner.resume_bending(trial, join);
                        if (curve_residual(trial, join, mm) > max_strain)
                            continue;
                        for (unsigned j = 1; j < last && clear; ++j) {
                            const auto anchor = crown_anchors[batch_index][indices.first + j];
                            const auto move = trial[j].sample.position - anchor;
                            const float reach = part_launch && j <= join ? 3.f : 8.f;
                            clear = length(move) <= reach * mm && !crosses_part(a, anchor, trial[j].sample.position) &&
                                (j < join || exterior_edit_supported(a, trial[j - 1].sample.position,
                                                                     trial[j].sample.position, mm, false));
                        }
                        if (!clear)
                            continue;
                    }
                    std::copy(trial.begin(), trial.end(), path.begin());
                    break;
                }
            }
        });
    }
    refine_diagnostics.comb_ms = refine_elapsed(comb_start);
    crown_ms += refine_diagnostics.comb_ms;
}

void RootedRefinement::recover_siblings() {
    std::vector<float> residual(count);
    parallel_ranges(count, o.thread_count, 128, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i)
            residual[i] = curve_residual(fitted_path(i), fitted_join(i), mm);
    });
    for (unsigned i = 0; i < d.curves.size(); ++i) {
        const auto &c = d.curves[i];
        if (residual[i] <= 1.02f && !c.stem_routed && !keep_authored_path(c))
            siblings[{c.lock_id, c.source_component}].push_back(i);
    }
    extras.resize(count);
    parallel_ranges(count, o.thread_count, 128, [&](auto first, auto last) {
        std::vector<DraftPoint> proposal;
        CurveRefiner refine(a, g);
        for (auto i = first; i < last; ++i) {
            const auto &c = d.curves[i];
            if (residual[i] <= 1.f || c.kind == CurveKind::conformal_undercoat || c.thin_tier || keep_authored_path(c))
                continue;
            const auto path = fitted_path(i);
            const auto join = fitted_join(i);
            auto &extra = extras[i];
            const bool ribbon = c.stem_routed || length(c.plume_width_axis) > .5f;
            extra.join = refine.recover(path, join, ribbon, extra.path);
            float best = extra.path.empty() ? residual[i] : curve_residual(extra.path, extra.join, mm);
            if (best < 1.02f || ribbon)
                continue;
            // The donor corrects shaft geometry. It cannot replace the
            // curve's individually fitted emergence from the parting bed.
            const bool preserve_launch = a.parting.split() && on_part(a, path.front().sample.position) &&
                std::abs(a.parting.distance(path.front().sample.position)) < 23.f * a.frame.scene_mm(1.f);
            float elastic = extra.path.empty() ? curve_residual(path, join, mm, false) :
                                                curve_residual(extra.path, extra.join, mm, false);
            const auto attempt = [&](unsigned donor) {
                if (donor == i || residual[donor] >= best || d.curves[donor].authored_shell_entry ||
                    d.curves[donor].braid_bundle != c.braid_bundle)
                    return;
                const auto sample = fitted_path(donor);
                const auto donor_join = fitted_join(donor);
                if (!align_with_sibling(a, path, join, sample, donor_join, mm, preserve_launch, proposal))
                    return;
                const auto candidate_join = preserve_launch ? join : donor_join;
                for (unsigned j = candidate_join + 1; j < proposal.size(); ++j) {
                    const auto gap = length(proposal[j].sample.position - proposal[j - 1].sample.position);
                    if (gap < 2.005f * mm || gap > 26.f * mm)
                        return;
                }
                const float error = curve_residual(proposal, candidate_join, mm);
                const float hard = curve_residual(proposal, candidate_join, mm, false);
                if (hard < elastic - .001f ? error <= best * 1.025f : hard <= elastic && error < best * .97f) {
                    best = error;
                    elastic = hard;
                    extra.path.swap(proposal);
                    extra.join = candidate_join;
                }
            };
            if (c.guide_curve_index >= 0 && unsigned(c.guide_curve_index) < d.guide_curve_count)
                attempt(unsigned(c.guide_curve_index));
            if (best <= 1.f)
                continue;
            const auto &table = std::as_const(siblings);
            const auto it = table.find({c.lock_id, c.source_component});
            if (it == table.end())
                continue;
            const auto nearby = [&](unsigned j) {
                const auto other = fitted_path(j);
                return length(other.front().sample.position - path.front().sample.position) +
                    length(other.back().sample.position - path.back().sample.position);
            };
            std::array<std::pair<float, unsigned>, 6> best_match;
            best_match.fill({16.f * mm, unsigned(count)});
            for (unsigned donor : it->second) {
                const std::pair candidate{nearby(donor), donor};
                auto where = std::lower_bound(best_match.begin(), best_match.end(), candidate);
                if (where != best_match.end()) {
                    std::move_backward(where, best_match.end() - 1, best_match.end());
                    *where = candidate;
                }
            }
            for (auto [gap, donor] : best_match) {
                if (donor == count || best <= 1.f)
                    break;
                attempt(donor);
            }
        }
    });
}

bool RootedRefinement::polish_residual_angles(std::span<const DraftPoint> src, unsigned src_join,
        std::vector<DraftPoint> &out_buf, unsigned &out_join, bool raised) const {
    constexpr float cos_goal = 0.7478f; // cos(41.6 deg) > cos(42.1 deg)
    const auto joint_cos = [](const DraftPoint &a_pt, const DraftPoint &b_pt, const DraftPoint &c_pt) {
        return dot(unit(b_pt.sample.position - a_pt.sample.position),
                   unit(c_pt.sample.position - b_pt.sample.position));
    };
    const auto worst_joint = [&](std::span<const DraftPoint> pts, unsigned &idx) {
        float worst = 1.f;
        idx = 0;
        for (unsigned j = 1; j + 1 < pts.size(); ++j) {
            if (!(pts[j - 1].radius > 0.f && pts[j].radius > 0.f && pts[j + 1].radius > 0.f))
                continue;
            const float c_val = joint_cos(pts[j - 1], pts[j], pts[j + 1]);
            if (c_val < worst) {
                worst = c_val;
                idx = j;
            }
        }
        return worst;
    };
    unsigned bad_j = 0;
    if (src.size() < 3 || worst_joint(src, bad_j) >= cos_goal)
        return false;

    const auto lerp_dp = [](const DraftPoint &p0, const DraftPoint &p1, float t) {
        return DraftPoint{interpolate(p0.sample, p1.sample, t),
                          std::lerp(p0.radius, p1.radius, t),
                          std::lerp(p0.volume_depth, p1.volume_depth, t),
                          std::lerp(p0.stream_u, p1.stream_u, t)};
    };
    bool orig_gather_cav_free = true;
    bool orig_ext_cav_free = true;
    for (unsigned s = 1; s < src.size(); ++s) {
        if (crosses_cavity(a, src[s - 1].sample.position, src[s].sample.position)) {
            if (s - 1 < src_join)
                orig_gather_cav_free = false;
            else
                orig_ext_cav_free = false;
        }
    }
    bool relax_cavity = false;
    const auto valid_seg = [&](Vec3f p, Vec3f q, bool ext, bool check_cav = true) {
        const float d_len = length(q - p);
        if (ext ? (d_len < 2.001f * mm || d_len > 26.001f * mm) : (d_len < 0.10f * mm))
            return false;
        if (!relax_cavity && check_cav && (ext ? orig_ext_cav_free : orig_gather_cav_free) && crosses_cavity(a, p, q))
            return false;
        if (open_head_edit_blocked(a, q) || open_head_edit_blocked(a, mix(p, q, 0.5f)))
            return false;
        if (!ext || !check_cav)
            return true;
        const auto m = mix(p, q, .5f);
        if (crown_sheet_zone(a, m) && d_len > 5.f * mm)
            return exterior_point_supported(a, m, mm, false);
        if (distal_lock_zone(a, m) && d_len > 9.f * mm)
            return exterior_point_supported(a, m, mm, true);
        return true;
    };

    const auto sync_stream_u = [](std::vector<DraftPoint> &pts) {
        if (pts.size() < 2)
            return;
        std::vector<float> cum(pts.size(), 0.f);
        for (std::size_t s = 1; s < pts.size(); ++s)
            cum[s] = cum[s - 1] + length(pts[s].sample.position - pts[s - 1].sample.position);
        const float tot = std::max(cum.back(), 1e-8f);
        pts.front().stream_u = 0.f;
        pts.back().stream_u = 1.f;
        for (std::size_t s = 1; s + 1 < pts.size(); ++s)
            pts[s].stream_u = std::clamp(cum[s] / tot, 1e-6f, 0.999999f);
        for (std::size_t s = 1; s + 1 < pts.size(); ++s)
            if (!(pts[s].stream_u > pts[s - 1].stream_u))
                pts[s].stream_u = std::nextafter(pts[s - 1].stream_u, 1.f);
        for (std::size_t s = pts.size() - 1; s-- > 1;)
            if (!(pts[s].stream_u < pts[s + 1].stream_u))
                pts[s].stream_u = std::nextafter(pts[s + 1].stream_u, 0.f);
    };

    // A short terminal cap needs to be reparameterized as a whole.
    // Moving the highest-turn control alone can make the next chord
    // too short. Refit the tip arc with both end stations fixed.
    const auto round_cap = [&](std::span<const DraftPoint> path, unsigned j, unsigned join,
                               std::vector<DraftPoint> &out) {
        if (j <= join || j + 5 < path.size())
            return false;
        const auto tip = path.back();
        for (unsigned back : {2u, 3u, 4u, 5u}) {
            if (j <= back || j - back < join)
                continue;
            const auto k = j - back;
            const auto start = path[k].sample.position;
            const auto tangent = unit(start - path[k - 1].sample.position);
            const CircularSpan cap(start, tangent, tip.sample.position);
            if (!(cap.arc > 2.1f * mm && cap.arc < 42.f * mm) || cap.sweep > 2.6f)
                continue;
            for (unsigned n = 2; n <= 6 && k + n < max_curve_controls; ++n) {
                out.assign(path.begin(), path.begin() + k + 1);
                for (unsigned step = 1; step <= n; ++step) {
                    const float u = float(step) / float(n);
                    auto q = step == n ? tip : lerp_dp(path[k], tip, u);
                    if (step < n)
                        q.sample.position = cap.at(u);
                    const auto p = out.back().sample.position;
                    const auto midpoint = mix(p, q.sample.position, .5f);
                    float deviation = INFINITY;
                    for (unsigned i = k + 1; i < path.size(); ++i) {
                        const auto l = path[i - 1].sample.position, r = path[i].sample.position;
                        const auto edge = r - l;
                        const float t = std::clamp(dot(midpoint - l, edge) / std::max(1e-15f, dot(edge, edge)), 0.f, 1.f);
                        deviation = std::min(deviation, length(midpoint - l - edge * t));
                    }
                    // This support test remains active during cavity
                    // relaxation. The local arc cannot wander from the
                    // authored end into the next lock.
                    if (deviation > (raised ? 1.90f : 2.85f) * mm ||
                        !valid_seg(p, q.sample.position, true, false) ||
                        !exterior_edit_supported(a, p, q.sample.position, mm) ||
                        joint_cos(out[out.size() - 2], out.back(), q) < cos_goal)
                        break;
                    out.push_back(q);
                }
                unsigned worst = 0;
                if (out.size() == k + n + 1 && worst_joint(out, worst) >= cos_goal)
                    return true;
            }
        }
        return false;
    };
    if (round_cap(src, bad_j, src_join, out_buf)) {
        out_join = src_join;
        return true;
    }
    std::vector<DraftPoint> buf(src.begin(), src.end());
    unsigned join = src_join;
    for (int iter = 0; iter < 64; ++iter) {
        if (iter == 32)
            relax_cavity = true;
        unsigned j = 0;
        const float cur_worst = worst_joint(buf, j);
        if (cur_worst >= cos_goal || j == 0)
            break;
        bool progressed = false;

        // 0. Reclaim a redundant straight-shaft control point when near the 56-control ceiling.
        if (buf.size() >= max_curve_controls - 2) {
            float best_straight = cos_goal;
            unsigned best_k = 0;
            for (unsigned k = join + 1; k + 1 < buf.size(); ++k) {
                if (k + 2 >= j && k <= j + 2)
                    continue;
                if (buf.size() - 1 < 4 || join + 2 > buf.size() - 1)
                    continue;
                const float c_here = joint_cos(buf[k - 1], buf[k], buf[k + 1]);
                if (c_here <= best_straight)
                    continue;
                if (!valid_seg(buf[k - 1].sample.position, buf[k + 1].sample.position, true))
                    continue;
                if (k >= 2 && joint_cos(buf[k - 2], buf[k - 1], buf[k + 1]) < cos_goal)
                    continue;
                if (k + 2 < buf.size() && joint_cos(buf[k - 1], buf[k + 1], buf[k + 2]) < cos_goal)
                    continue;
                best_straight = c_here;
                best_k = k;
            }
            if (best_k > join)
                buf.erase(buf.begin() + best_k);
            j = 0;
            if (worst_joint(buf, j) >= cos_goal || j == 0)
                break;
        }

        // 1. Symmetric or asymmetric real-chord bevel on any >41.6 deg joint where adjacent spans have room.
        if (buf.size() < max_curve_controls) {
            for (unsigned pass_cand = 0; pass_cand < 2 && !progressed; ++pass_cand) {
                for (unsigned cand_j = 1; cand_j + 1 < buf.size() && !progressed; ++cand_j) {
                    if (pass_cand == 0 && cand_j != j)
                        continue;
                    if (!(buf[cand_j - 1].radius > 0.f && buf[cand_j].radius > 0.f && buf[cand_j + 1].radius > 0.f))
                        continue;
                    if (joint_cos(buf[cand_j - 1], buf[cand_j], buf[cand_j + 1]) >= cos_goal)
                        continue;
                    const float l0 = length(buf[cand_j].sample.position - buf[cand_j - 1].sample.position);
                    const float l1 = length(buf[cand_j + 1].sample.position - buf[cand_j].sample.position);
                    float cut0 = 0.f, cut1 = 0.f;
                    unsigned new_join = join;
                    bool can_split = false;
                    if (cand_j > join && l0 >= 4.15f * mm && l1 >= 4.15f * mm) {
                        cut0 = cut1 = std::clamp(0.36f * std::min(l0, l1), 2.05f * mm, 6.0f * mm);
                        can_split = (l0 - cut0 >= 2.005f * mm) && (l1 - cut1 >= 2.005f * mm);
                    } else if (cand_j > join && l0 >= 2.08f * mm && l1 >= 4.25f * mm) {
                        cut0 = std::min(0.45f * l0, l0 - 2.015f * mm);
                        cut1 = std::clamp(2.25f * mm, 2.05f * mm, l1 - 2.015f * mm);
                        can_split = (cut0 > 0.04f * mm) && (l1 - cut1 >= 2.005f * mm);
                    } else if (cand_j > join && l1 >= 2.08f * mm && l0 >= 4.25f * mm) {
                        cut1 = std::min(0.45f * l1, l1 - 2.015f * mm);
                        cut0 = std::clamp(2.25f * mm, 2.05f * mm, l0 - 2.015f * mm);
                        can_split = (cut1 > 0.04f * mm) && (l0 - cut0 >= 2.005f * mm);
                    } else if (cand_j < join && join < max_gather_controls && l0 >= 0.22f * mm && l1 >= 0.22f * mm) {
                        cut0 = std::clamp(0.38f * l0, 0.105f * mm, std::min(2.5f * mm, l0 - 0.105f * mm));
                        cut1 = std::clamp(0.38f * l1, 0.105f * mm, std::min(2.5f * mm, l1 - 0.105f * mm));
                        new_join = join + 1;
                        can_split = (l0 - cut0 >= 0.102f * mm) && (l1 - cut1 >= 0.102f * mm);
                    } else if (cand_j == join && join < max_gather_controls && l0 >= 0.22f * mm && l1 >= 2.25f * mm) {
                        cut0 = std::clamp(0.38f * l0, 0.105f * mm, std::min(2.5f * mm, l0 - 0.105f * mm));
                        cut1 = std::clamp(0.32f * l1, 0.15f * mm, std::min(4.0f * mm, l1 - 2.02f * mm));
                        new_join = join + 1;
                        can_split = (l0 - cut0 >= 0.102f * mm) && (l1 - cut1 >= 2.005f * mm);
                    } else if (cand_j == join && l0 >= 0.25f * mm && l1 >= 4.15f * mm) {
                        cut0 = std::clamp(0.38f * l0, 0.105f * mm, std::min(2.5f * mm, l0 - 0.105f * mm));
                        cut1 = std::clamp(0.36f * l1, 2.05f * mm, 6.0f * mm);
                        can_split = (l1 - cut1 >= 2.005f * mm);
                    }
                    if (can_split && new_join >= 2 && new_join + 2 <= buf.size() + 1) {
                        const auto before = lerp_dp(buf[cand_j], buf[cand_j - 1], cut0 / l0);
                        const auto after = lerp_dp(buf[cand_j], buf[cand_j + 1], cut1 / l1);
                        if (valid_seg(buf[cand_j - 1].sample.position, before.sample.position, (cand_j - 1) >= new_join) &&
                            valid_seg(before.sample.position, after.sample.position, cand_j >= new_join) &&
                            valid_seg(after.sample.position, buf[cand_j + 1].sample.position, (cand_j + 1) >= new_join) &&
                            joint_cos(buf[cand_j - 1], before, after) > cur_worst + 1e-3f &&
                            joint_cos(before, after, buf[cand_j + 1]) > cur_worst + 1e-3f) {
                            buf[cand_j] = before;
                            buf.insert(buf.begin() + cand_j + 1, after);
                            if (!(buf[cand_j].stream_u > buf[cand_j - 1].stream_u &&
                                  buf[cand_j + 1].stream_u > buf[cand_j].stream_u &&
                                  buf[cand_j + 1].stream_u < buf[cand_j + 2].stream_u))
                                sync_stream_u(buf);
                            join = new_join;
                            progressed = true;
                        }
                    }
                }
            }
        }
        if (progressed)
            continue;

        // 2. Guarded local Laplacian midpoint relaxation around the sharp joint.
        const unsigned k_lo = j > 2 ? j - 2 : 1u;
        const unsigned k_hi = std::min<unsigned>(unsigned(buf.size() - 2), j + 2);
        for (unsigned pass = 0; pass < 3; ++pass) {
            for (unsigned k = k_lo; k <= k_hi; ++k) {
                const auto orig = buf[k].sample.position;
                const auto mid = mix(buf[k - 1].sample.position, buf[k + 1].sample.position, 0.5f);
                const auto local_min_cos = [&]() {
                    float m = 1.f;
                    const unsigned a_idx = k > 1 ? k - 1 : 1u;
                    const unsigned b_idx = std::min<unsigned>(unsigned(buf.size() - 2), k + 1);
                    for (unsigned q = a_idx; q <= b_idx; ++q)
                        m = std::min(m, joint_cos(buf[q - 1], buf[q], buf[q + 1]));
                    return m;
                };
                const float before_cos = local_min_cos();
                const auto n_out = unit(buf[k].sample.outward);
                for (float lift : {0.f, 0.35f, 0.85f, -0.35f}) {
                    if (progressed)
                        break;
                    for (float alpha : {0.46f, 0.30f, 0.18f, 0.09f}) {
                        buf[k].sample.position = mix(orig, mid, alpha) + n_out * (lift * mm * alpha);
                        if (valid_seg(buf[k - 1].sample.position, buf[k].sample.position, (k - 1) >= join) &&
                            valid_seg(buf[k].sample.position, buf[k + 1].sample.position, k >= join) &&
                            local_min_cos() > before_cos + 1e-4f) {
                            progressed = true;
                            break;
                        }
                        buf[k].sample.position = orig;
                    }
                }
            }
        }
        if (progressed)
            continue;

        // 3. Coupled local window fairing + equal-arc resampling (resolves short-chord + sharp-turn pairs).
        for (unsigned rad : {1u, 2u, 3u, 5u, 9u, 18u, 32u, 64u}) {
            if (progressed)
                break;
            const bool pure_ext = j > join;
            const unsigned wa = pure_ext ? (j > join + rad ? j - rad : join) : 0u;
            const unsigned wb = std::min<unsigned>(unsigned(buf.size() - 1), (pure_ext ? j : join) + rad);
            if (wb <= wa + 1)
                continue;
            constexpr unsigned N_SUB = 64;
            std::vector<DraftPoint> dense(N_SUB + 1);
            std::vector<float> src_cum(wb - wa + 1, 0.f);
            for (unsigned s = wa + 1; s <= wb; ++s)
                src_cum[s - wa] = src_cum[s - wa - 1] + length(buf[s].sample.position - buf[s - 1].sample.position);
            const float raw_L = src_cum[wb - wa];
            if (raw_L <= 0.3f * mm)
                continue;
            unsigned cur_seg = 0;
            for (unsigned s = 0; s <= N_SUB; ++s) {
                const float target_d = raw_L * float(s) / float(N_SUB);
                while (cur_seg + 1 < wb - wa && src_cum[cur_seg + 1] < target_d)
                    ++cur_seg;
                const float seg_d = std::max(src_cum[cur_seg + 1] - src_cum[cur_seg], 1e-8f);
                const float t = std::clamp((target_d - src_cum[cur_seg]) / seg_d, 0.f, 1.f);
                dense[s] = lerp_dp(buf[wa + cur_seg], buf[wa + cur_seg + 1], t);
            }
            for (int smooth_iters : {8, 28, 90, 240, 480}) {
                if (progressed)
                    break;
                auto base_work = dense;
                std::vector<Vec3f> nxt(N_SUB + 1);
                for (int it = 0; it < smooth_iters; ++it) {
                    nxt[0] = base_work[0].sample.position;
                    nxt[N_SUB] = base_work[N_SUB].sample.position;
                    for (unsigned s = 1; s < N_SUB; ++s)
                        nxt[s] = mix(base_work[s].sample.position,
                                     mix(base_work[s - 1].sample.position, base_work[s + 1].sample.position, 0.5f), 0.5f);
                    for (unsigned s = 1; s < N_SUB; ++s)
                        base_work[s].sample.position = nxt[s];
                }
                for (float lift_mm : {0.f, 0.55f, 1.25f, -0.45f}) {
                    if (progressed)
                        break;
                    auto work = base_work;
                    if (lift_mm != 0.f) {
                        for (unsigned s = 1; s < N_SUB; ++s) {
                            const float bell = std::sin(std::numbers::pi_v<float> * float(s) / float(N_SUB));
                            work[s].sample.position = work[s].sample.position + unit(work[s].sample.outward) * (lift_mm * mm * bell);
                        }
                    }
                    std::vector<float> d_cum(N_SUB + 1, 0.f);
                    for (unsigned s = 1; s <= N_SUB; ++s)
                        d_cum[s] = d_cum[s - 1] + length(work[s].sample.position - work[s - 1].sample.position);
                    float smooth_L = d_cum[N_SUB];
                    if (!pure_ext && wb + 1 == buf.size() && wb > join && smooth_L < 2.35f * mm) {
                        const auto ext_dir = unit(work[N_SUB].sample.position - work[0].sample.position);
                        if (length(ext_dir) > 0.5f) {
                            const float grow = 2.38f * mm - smooth_L;
                            for (unsigned s = 1; s <= N_SUB; ++s)
                                work[s].sample.position = work[s].sample.position + ext_dir * (grow * float(s) / float(N_SUB));
                            for (unsigned s = 1; s <= N_SUB; ++s)
                                d_cum[s] = d_cum[s - 1] + length(work[s].sample.position - work[s - 1].sample.position);
                            smooth_L = d_cum[N_SUB];
                        }
                    }
                    const auto sample_work = [&](float dist) {
                        dist = std::clamp(dist, 0.f, smooth_L);
                        unsigned idx_s = 0;
                        while (idx_s + 1 < N_SUB && d_cum[idx_s + 1] < dist)
                            ++idx_s;
                        const float span_d = std::max(d_cum[idx_s + 1] - d_cum[idx_s], 1e-8f);
                        return lerp_dp(work[idx_s], work[idx_s + 1], std::clamp((dist - d_cum[idx_s]) / span_d, 0.f, 1.f));
                    };

                    const auto accept_cand = [&](std::vector<DraftPoint> &cand, unsigned cand_join, unsigned tail_rem) -> bool {
                        if (cand.size() < 4 || cand.size() > max_curve_controls ||
                            cand_join < 2 || cand_join > max_gather_controls || cand_join + 2 > cand.size())
                            return false;
                        const unsigned cand_wb = unsigned(cand.size() - 1 - tail_rem);
                        if (cand_wb > wa + 1 && cand[cand_wb].stream_u > cand[wa].stream_u) {
                            float win_arc = 0.f;
                            for (unsigned s = wa + 1; s <= cand_wb; ++s)
                                win_arc += length(cand[s].sample.position - cand[s - 1].sample.position);
                            float acc = 0.f;
                            for (unsigned s = wa + 1; s < cand_wb; ++s) {
                                acc += length(cand[s].sample.position - cand[s - 1].sample.position);
                                const float frac = std::clamp(acc / std::max(win_arc, 1e-8f), 1e-4f, 0.9999f);
                                cand[s].stream_u = std::max(std::nextafter(cand[s - 1].stream_u, 1.f),
                                                            std::lerp(cand[wa].stream_u, cand[cand_wb].stream_u, frac));
                            }
                        }
                        bool mono = (cand.front().stream_u == 0.f && cand.back().stream_u == 1.f);
                        for (unsigned s = 1; mono && s < cand.size(); ++s)
                            mono = (cand[s].stream_u > cand[s - 1].stream_u);
                        if (!mono)
                            sync_stream_u(cand);
                        for (unsigned s = 1; s < cand.size(); ++s) {
                            const bool modified_seg = (s > wa) && (s + tail_rem < cand.size());
                            if (!(cand[s].stream_u > cand[s - 1].stream_u) ||
                                !valid_seg(cand[s - 1].sample.position, cand[s].sample.position, (s - 1) >= cand_join, modified_seg))
                                return false;
                        }
                        unsigned dummy_j = 0;
                        if (worst_joint(cand, dummy_j) <= cur_worst + 1e-3f)
                            return false;
                        buf.swap(cand);
                        join = cand_join;
                        return true;
                    };

                    for (float curv_gain : {0.f, 8.f, 20.f}) {
                        if (progressed)
                            break;
                        std::vector<float> w_cum(N_SUB + 1, 0.f);
                        for (unsigned s = 1; s <= N_SUB; ++s) {
                            const float ds = d_cum[s] - d_cum[s - 1];
                            float turn_boost = 0.f;
                            if (curv_gain > 0.f && s < N_SUB) {
                                const float c_ang = std::clamp(joint_cos(work[s - 1], work[s], work[s + 1]), -1.f, 1.f);
                                turn_boost = curv_gain * std::acos(c_ang) / std::max(ds / mm, 0.2f);
                            }
                            w_cum[s] = w_cum[s - 1] + ds * (1.f + turn_boost);
                        }
                        const auto map_weighted_arc = [&](float a_dist, float b_dist, unsigned m_segs, std::vector<float> &out_d) {
                            out_d.resize(m_segs + 1);
                            out_d[0] = a_dist;
                            out_d[m_segs] = b_dist;
                            if (m_segs <= 1)
                                return;
                            auto w_at = [&](float dist) {
                                unsigned idx_s = 0;
                                while (idx_s + 1 < N_SUB && d_cum[idx_s + 1] < dist)
                                    ++idx_s;
                                const float span_d = std::max(d_cum[idx_s + 1] - d_cum[idx_s], 1e-8f);
                                return std::lerp(w_cum[idx_s], w_cum[idx_s + 1], std::clamp((dist - d_cum[idx_s]) / span_d, 0.f, 1.f));
                            };
                            const float wa_w = w_at(a_dist), wb_w = w_at(b_dist);
                            unsigned idx_s = 0;
                            for (unsigned s = 1; s < m_segs; ++s) {
                                const float tw = std::lerp(wa_w, wb_w, float(s) / float(m_segs));
                                while (idx_s + 1 < N_SUB && w_cum[idx_s + 1] < tw)
                                    ++idx_s;
                                const float span_w = std::max(w_cum[idx_s + 1] - w_cum[idx_s], 1e-8f);
                                out_d[s] = std::lerp(d_cum[idx_s], d_cum[idx_s + 1], std::clamp((tw - w_cum[idx_s]) / span_w, 0.f, 1.f));
                            }
                            // Project adjacent arc gaps into [2.08 mm, 25.35 mm] via forward-backward clamping.
                            const float min_step = 2.08f * mm, max_step = 25.35f * mm;
                            for (int pass_c = 0; pass_c < 6; ++pass_c) {
                                for (unsigned s = 1; s < m_segs; ++s) {
                                    const float lo = std::max(out_d[s - 1] + min_step, b_dist - float(m_segs - s) * max_step);
                                    const float hi = std::min(out_d[s - 1] + max_step, b_dist - float(m_segs - s) * min_step);
                                    if (lo <= hi)
                                        out_d[s] = std::clamp(out_d[s], lo, hi);
                                }
                            }
                        };

                        for (int delta_pts : {0, -1, 1, -2, 2, -3, -4, 4, 7}) {
                            if (progressed)
                                break;
                            std::vector<DraftPoint> cand;
                            std::vector<float> arc_targets;
                            const unsigned tail_rem = unsigned(buf.size() - 1 - wb);
                            if (pure_ext) {
                                const unsigned m_lo = std::max(1u, unsigned(std::ceil(smooth_L / (25.35f * mm))));
                                const unsigned m_hi_phys = unsigned(std::floor(smooth_L / (2.03f * mm)));
                                const unsigned max_avail = max_curve_controls > (wa + tail_rem + 1) ? max_curve_controls - wa - tail_rem - 1 : 0u;
                                const unsigned m_hi = std::min(m_hi_phys, max_avail);
                                if (m_lo > m_hi)
                                    break;
                                const int raw_m = int(wb - wa) + delta_pts;
                                if (raw_m < int(m_lo) || raw_m > int(m_hi))
                                    continue;
                                const unsigned m_pref = unsigned(raw_m);
                                map_weighted_arc(0.f, smooth_L, m_pref, arc_targets);
                                cand.insert(cand.end(), buf.begin(), buf.begin() + wa + 1);
                                for (unsigned s = 1; s < m_pref; ++s)
                                    cand.push_back(sample_work(arc_targets[s]));
                                cand.insert(cand.end(), buf.begin() + wb, buf.end());
                                if (accept_cand(cand, join, tail_rem)) {
                                    progressed = true;
                                    break;
                                }
                            } else {
                                for (int gat_delta : {0, 1, -1, -2}) {
                                    if (progressed)
                                        break;
                                    const int m_gat_raw = int(join) + gat_delta;
                                    if (m_gat_raw < 2 || m_gat_raw > int(max_gather_controls))
                                        continue;
                                    const unsigned m_gat = unsigned(m_gat_raw);
                                    const float min_gat = 0.14f * float(m_gat) * mm;
                                    if (wb == join) {
                                        if (smooth_L < min_gat || tail_rem < 1)
                                            continue;
                                        cand.clear();
                                        cand.push_back(buf[0]);
                                        for (unsigned s = 1; s < m_gat; ++s)
                                            cand.push_back(sample_work(smooth_L * float(s) / float(m_gat)));
                                        cand.insert(cand.end(), buf.begin() + wb, buf.end());
                                        if (accept_cand(cand, m_gat, tail_rem)) {
                                            progressed = true;
                                            break;
                                        }
                                    } else {
                                        const unsigned max_avail = max_curve_controls > (m_gat + tail_rem + 1) ? max_curve_controls - m_gat - tail_rem - 1 : 0u;
                                        const int raw_m_ext = int(wb - join) + delta_pts;
                                        if (raw_m_ext < 1 || raw_m_ext > int(max_avail))
                                            continue;
                                        const unsigned m_ext = unsigned(raw_m_ext);
                                        const float min_ext = 2.16f * float(m_ext) * mm;
                                        const float max_ext = 25.30f * float(m_ext) * mm;
                                        if (smooth_L < min_gat + 2.04f * float(m_ext) * mm)
                                            continue;
                                        const float orig_gat_frac = std::clamp(src_cum[join] / raw_L, 0.08f, 0.90f);
                                        const float gat_hi = std::max(min_gat, smooth_L - std::min(min_ext, smooth_L - min_gat));
                                        const float gat_lo = std::max(min_gat, smooth_L - max_ext);
                                        if (gat_lo > gat_hi)
                                            continue;
                                        for (float target_frac : {orig_gat_frac, 0.22f, 0.48f}) {
                                            const float gat_L = std::clamp(smooth_L * target_frac, gat_lo, gat_hi);
                                            cand.clear();
                                            cand.push_back(buf[0]);
                                            for (unsigned s = 1; s <= m_gat; ++s)
                                                cand.push_back(sample_work(gat_L * float(s) / float(m_gat)));
                                            map_weighted_arc(gat_L, smooth_L, m_ext, arc_targets);
                                            for (unsigned s = 1; s < m_ext; ++s)
                                                cand.push_back(sample_work(arc_targets[s]));
                                            cand.insert(cand.end(), buf.begin() + wb, buf.end());
                                            if (accept_cand(cand, m_gat, tail_rem)) {
                                                progressed = true;
                                                break;
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        if (!progressed && j + 2 == buf.size() && buf.size() >= 4) {
            // Free distal tip hook: align last segment gently toward incoming tangent while preserving chord length.
            const auto p_prev2 = buf[j - 1].sample.position;
            const auto p_prev1 = buf[j].sample.position;
            const auto orig_tip = buf[j + 1].sample.position;
            const float tip_len = length(orig_tip - p_prev1);
            const auto dir_in = unit(p_prev1 - p_prev2);
            const auto dir_out = unit(orig_tip - p_prev1);
            const auto n_out = unit(buf[j + 1].sample.outward);
            for (float lift : {0.f, 0.25f, -0.25f}) {
                if (progressed)
                    break;
                for (float alpha : {0.35f, 0.55f, 0.75f, 0.90f, 0.98f}) {
                    const auto new_dir = unit(mix(dir_out, dir_in, alpha) + n_out * lift);
                    const auto cand_tip = p_prev1 + new_dir * tip_len;
                    if (valid_seg(p_prev1, cand_tip, j >= join)) {
                        buf[j + 1].sample.position = cand_tip;
                        if (joint_cos(buf[j - 1], buf[j], buf[j + 1]) > cur_worst + 1e-3f) {
                            progressed = true;
                            break;
                        }
                        buf[j + 1].sample.position = orig_tip;
                    }
                }
            }
        }
        if (!progressed && !raised && j > join + 1 && j + 4 >= buf.size()) {
            const auto tip = buf.back().sample.position;
            const auto before = buf[j - 1].sample.position;
            const auto incoming = unit(before - buf[j - 2].sample.position);
            const auto outgoing = unit(tip - buf[j].sample.position);
            const float width = length(tip - before);
            if (width < 8.f * mm && dot(incoming, outgoing) < .10f) {
                buf.resize(j);
                buf.back().stream_u = 1.f;
                progressed = true;
            }
        }
        if (!progressed) {
            if (!relax_cavity) {
                relax_cavity = true;
                continue;
            }
            break;
        }
    }
    unsigned check_j = 0;
    if (worst_joint(buf, check_j) <= worst_joint(src, bad_j))
        return false;
    out_buf.swap(buf);
    out_join = join;
    return true;
}

// Enforcing a per-joint angle bound alone allows a succession of opposite
// bends when the envelope seats adjacent controls on different facets. Fair
// the approach and its tangent as one nonuniform string. Hold the follicle
// and the measured shaft fixed, and stay in the local support corridor.
bool fair_launch(const SourceAnalysis &a, std::span<const DraftPoint> path, unsigned join,
                 float mm, std::vector<DraftPoint> &trial) {
    if (path.size() < 4)
        return false;
    const unsigned end = std::min(join + 4, unsigned(path.size() - 1));
    const auto bend = [end](std::span<const DraftPoint> points) {
        float sum = 0.f;
        for (unsigned j = 1; j < end; ++j)
            sum += turning(points[j].sample.position - points[j - 1].sample.position,
                           points[j + 1].sample.position - points[j].sample.position);
        return sum;
    };
    const float initial = bend(path);
    if (initial < 1.45f)
        return false;
    trial.assign(path.begin(), path.end());
    for (unsigned pass = 0; pass < 8; ++pass) {
        for (unsigned k = 1; k < end; ++k) {
            const auto j = pass % 2 ? end - k : k;
            const auto l = trial[j - 1].sample.position, r = trial[j + 1].sample.position;
            auto &p = trial[j].sample.position;
            const float left = length(p - l), right = length(r - p);
            if (std::min(left, right) < .05f * mm)
                continue;
            const auto seat = path[j].sample.position;
            const auto shift = mix(p, mix(l, r, left / (left + right)), .52f) - seat;
            const float reach = (j <= join ? 6.f : 3.5f) * mm;
            const auto q = seat + shift * std::min(1.f, reach / std::max(length(shift), .01f * mm));
            if (length(q - p) < .01f * mm || length(q - l) < (j > join ? 2.01f : .1f) * mm ||
                length(q - r) < (j >= join ? 2.01f : .1f) * mm)
                continue;
            p = q;
        }
    }
    // Include the first fixed hinge. A line search can also move an
    // otherwise safe segment across a fold, so certify the actual trial.
    const auto error = sampling_fault(path, join, mm, 1, end + 1).error;
    const auto strain = curve_residual(path, join, mm);
    for (int retry = 0; retry < 5; ++retry) {
        if (sampling_fault(trial, join, mm, 1, end + 1).error <= error &&
            curve_residual(trial, join, mm) <= strain) {
            if (bend(trial) + .05f >= initial)
                return false;
            bool clear = true;
            for (unsigned j = 1; j <= end && clear; ++j) {
                const auto l = trial[j - 1].sample.position, q = trial[j].sample.position;
                const auto seat = path[j].sample.position;
                clear = !crosses_cavity(a, l, q) && !open_head_edit_blocked(a, q) &&
                        !crosses_part(a, seat, q) && !crosses_cavity(a, seat, q);
            }
            if (clear)
                return true;
        }
        for (unsigned j = 1; j < end; ++j)
            trial[j].sample.position = mix(path[j].sample.position, trial[j].sample.position, .5f);
    }
    return false;
}

// Even a successful upstream seat may increase accumulated bending at the
// handoff. Re-fair this window at fixed pins after occupancy is settled;
// never accept a gain that trades a reversal for a spike or crosses a bank.
void finish_launch_windows(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o, GroomDraft &d) {
    if (a.scalp.is_explicit)
        return;
    const auto mm = a.frame.canonical_mm(1.f);
    parallel_ranges(d.curves.size(), o.thread_count, 128, [&](auto first, auto last) {
        std::vector<DraftPoint> trial;
        for (auto i = first; i < last; ++i) {
            const auto &c = d.curves[i];
            if (c.braid_bundle >= 0 || c.updo_region == MTG_UPDO_COIL || c.thin_tier || c.authored_shell_entry ||
                c.pin.triangle < 0 || length(c.plume_width_axis) > .5f ||
                (c.feature >= 0 && f.features[c.feature].kind == FeatureKind::ahoge))
                continue;
            const auto join = c.scalp_gather_end;
            const auto path = std::span(d.points).subspan(c.points.first, c.points.count);
            const auto end = std::min(join + 4, unsigned(path.size() - 1));
            const auto launch = unit(path[1].sample.position - path[0].sample.position);
            const auto n = geodesic_detail::scalp_normal(a, c.pin);
            const auto energy = [&](std::span<const DraftPoint> p) {
                float bend = 0.f, minimum = 1.f;
                const auto initial = unit(p[1].sample.position - p[0].sample.position);
                auto previous = initial;
                for (unsigned j = 2; j <= end; ++j) {
                    const auto next = unit(p[j].sample.position - p[j - 1].sample.position);
                    bend += length(next - previous) * (j <= join + 3 ? 1.f : .45f);
                    minimum = std::min(minimum, dot(initial, next));
                    previous = next;
                }
                return std::pair{bend, minimum};
            };
            const auto [bend, minimum] = energy(path);
            if (bend < 1.33f)
                continue;
            trial.assign(path.begin(), path.end());
            // Relax individual supported hinges. At a tie, one immovable
            // throat witness must not veto fairing the whole upstream bank.
            for (unsigned pass = 0; pass < 4; ++pass) {
                for (unsigned k = 1; k < end; ++k) {
                    const auto j = pass % 2 ? end - k : k;
                    const auto l = trial[j - 1].sample.position, r = trial[j + 1].sample.position;
                    auto &p = trial[j].sample.position;
                    const auto seat = path[j].sample.position;
                    const float left = length(p - l), right = length(r - p);
                    const auto delta = mix(p, mix(l, r, left / (left + right)), .45f) - seat;
                    const auto limit = (j < join ? 3.2f : 1.85f) * mm;
                    const auto x = seat + unit(delta) * std::min(limit, length(delta));
                    if (length(x - p) < .02f * mm || length(x - l) < (j > join ? 2.01f : .08f) * mm ||
                        length(r - x) < (j >= join ? 2.01f : .08f) * mm || crosses_part(a, p, x) ||
                        crosses_cavity(a, p, x) || open_head_edit_blocked(a, x) ||
                        (a.explicit_head && !explicit_head_clear(a, x, trial[j].radius + .055f * mm)))
                        continue;
                    const auto safe = [&](Vec3f from, Vec3f to, unsigned edge) {
                        if (crosses_cavity(a, from, to) || crosses_part(a, from, to) ||
                            (a.explicit_head && !explicit_head_clear(a, mix(from, to, .5f), trial[j].radius + .055f * mm)))
                            return false;
                        return edge <= join ? scalp_approach_supported(a, from, to, false)
                                            : exterior_edit_supported(a, from, to, mm);
                    };
                    if (safe(l, x, j) && safe(x, r, j + 1))
                        p = x;
                }
            }
            const auto dir = unit(trial[1].sample.position - trial[0].sample.position);
            const auto [next, worst] = energy(trial);
            if (next >= bend - .035f || worst < std::min(-.14f, minimum) || dot(dir, launch) < .85f ||
                dot(dir, n) < std::min(.06f, dot(launch, n)) || dot(dir, n) > std::max(.91f, dot(launch, n)) ||
                sampling_fault(trial, join, mm, 1, end + 1).error > 0.f ||
                curve_residual(trial, join, mm) > std::max(1.f, curve_residual(path, join, mm)))
                continue;
            std::copy_n(trial.begin()+1,end-1,path.begin()+1);
        }
    });
}

void RootedRefinement::refine_silhouettes() {
    // Keep inboard movement local to the unsupported span. Resolve its
    // chord and turning constraints at the same time as its shell contact.
    const auto fit_envelope = [&](std::span<const DraftPoint> input, unsigned join, bool raised,
                                  std::vector<DraftPoint> &result, unsigned &iterations, bool finish_joint = false,
                                  bool roof_only = false) {
        const auto correction = [&](Vec3f p, bool exterior) {
            const bool crown = crown_sheet_zone(a, p);
            if (roof_only && !crown)
                return Vec3f{};
            const bool distal = exterior && !raised && distal_lock_zone(a, p);
            const bool underneath = exterior && !raised && p.z < a.cranial.head_center.z - 1.12f * a.cranial.skull_radius;
            if (!crown && !distal && !underneath)
                return Vec3f{};
            const auto wall = nearest_exterior(a, p, (crown ? 31.f : 23.f) * mm, {});
            if (!wall)
                return Vec3f{};
            const auto offset = p - wall->position;
            const float gap = dot(offset, wall->normal);
            if (roof_only) {
                const float excess = crown_excess(a, p, gap, mm);
                return excess > .95f * mm ? unit(a.cranial.head_center - p) * (excess - .35f * mm) : Vec3f{};
            }
            const float tolerance = (crown ? 1.30f : distal ? 2.05f : 3.45f) * mm;
            if (gap > tolerance && (crown || distal || gap > .60f * wall->distance)) {
                if (crown) {
                    const auto radial = unit(p - a.cranial.head_center);
                    const float outward = dot(radial, wall->normal);
                    // Crossing a facet boundary can change the tangential
                    // component of the nearest hit. Move inboard along the
                    // radial channel when that still closes the local gap.
                    if (outward > .43f)
                        return radial * (-std::min(19.f * mm, (gap - .32f * mm) / outward));
                }
                return offset * (-(gap - .48f * mm) / gap);
            }
            if (distal && wall->distance > 4.f * mm && !distal_tube_contains(a, p, *wall, 23.f * mm))
                return offset * (-1.f + (1.1f * mm) / wall->distance);
            return Vec3f{};
        };
        const auto span_error = [&](std::span<const DraftPoint> path) {
            float error = 0.f;
            for (unsigned i = 1; i < path.size(); ++i) {
                const auto p = path[i - 1].sample.position, q = path[i].sample.position;
                for (float t : {.25f, .5f, .75f, 1.f})
                    error = std::max(error, length(correction(mix(p, q, t), i > join)) / mm);
            }
            return error;
        };
        const float initial_error = span_error(input);
        const float initial_bend = curve_residual(input, join, mm);
        // The second fit is for a geometric arch. Small roof offsets are
        // already handled by the first, curvature-constrained fit.
        if (!finish_joint && (roof_only ? initial_error < 1.85f : initial_error == 0.f))
            return false;
        result.assign(input.begin(), input.end());
        const unsigned last = unsigned(result.size() - 1);
        const auto at = [&](unsigned j) -> Vec3f & { return result[j].sample.position; };
        thread_local std::vector<std::uint32_t> ver;
        thread_local std::vector<std::pair<std::uint32_t, std::uint32_t>> seg_clean;
        ver.assign(result.size(), 1u);
        seg_clean.assign(result.size(), {0u, 0u});
        bool any_moved = false;
        const auto move = [&](unsigned j, Vec3f step) {
            if (!j || length(step) < .003f * mm)
                return;
            const auto old = at(j);
            auto q = old + step;
            const auto seat = input[j].sample.position;
            const float reach = (roof_only ? 22.f : finish_joint ? 5.f : raised ? 2.f : j < join ? 10.f : 20.f) * mm;
            const auto displacement = q - seat;
            if (length(displacement) > reach)
                q = seat + unit(displacement) * reach;
            if (crosses_cavity(a, old, q) || open_head_edit_blocked(a, q) ||
                (j <= join && crosses_part(a, old, q)))
                return;
            if (q.x != old.x || q.y != old.y || q.z != old.z) {
                at(j) = q;
                ++ver[j];
                any_moved = true;
            }
        };
        const unsigned limit_passes = roof_only ? 74u : finish_joint ? 120u : initial_error > 3.1f ? 42u : 18u;
        unsigned passes = 0;
        while (passes < limit_passes) {
            ++passes;
            any_moved = false;
            if (!finish_joint) {
                for (unsigned i = 1; i <= last; ++i) {
                    const auto v0 = ver[i - 1], v1 = ver[i];
                    if (seg_clean[i].first == v0 && seg_clean[i].second == v1)
                        continue;
                    for (float t : {.25f, .50f, .75f, 1.f}) {
                        const auto delta = correction(mix(at(i - 1), at(i), t), i > join);
                        const float u = 1.f - t;
                        const float w = .47f / (t * t + u * u);
                        move(i - 1, delta * (w * u));
                        move(i, delta * (w * t));
                    }
                    if (ver[i - 1] == v0 && ver[i] == v1)
                        seg_clean[i] = {v0, v1};
                }
            }
            for (unsigned i = 1; i < last; ++i) {
                const auto d0 = at(i) - at(i - 1), d1 = at(i + 1) - at(i);
                const float l0 = length(d0), l1 = length(d1);
                if (std::min(l0, l1) < 1e-8f)
                    continue;
                const auto t0 = d0 * (1.f / l0), t1 = d1 * (1.f / l1);
                const float mean = .5f * (l0 + l1) / mm;
                const float curvature_limit = (i >= .78f * last ? .137f : .089f) * mean;
                const float limit = finish_joint ? .710f : std::min(.712f, std::max(.135f, curvature_limit));
                const float target = std::cos(limit), actual = dot(t0, t1);
                if (actual >= target)
                    continue;
                // Project the tangent constraint in the masses of all
                // three stations. Moving only the pivot shortens both
                // chords and can lock the bend at the length bound.
                const auto left = (t0 * actual - t1) * (1.f / l0);
                const auto right = (t0 - t1 * actual) * (1.f / l1);
                const auto pivot = (left + right) * -1.f;
                const float w0 = i > 1 ? .64f : 0.f, w1 = i + 1 < last ? .64f : .12f;
                const float sum = dot(pivot, pivot) + w0 * dot(left, left) + w1 * dot(right, right);
                if (sum <= 1e-12f)
                    continue;
                const float strength = .86f * (target - actual) / sum;
                move(i - 1, left * (w0 * strength));
                move(i, pivot * strength);
                move(i + 1, right * (w1 * strength));
            }
            for (unsigned i = join + 1; i <= last; ++i) {
                const auto delta = at(i) - at(i - 1);
                const float span = length(delta);
                const float clipped = std::clamp(span, 2.016f * mm, 25.984f * mm);
                if (span == clipped)
                    continue;
                const auto stretch = unit(delta) * (.48f * (clipped - span));
                move(i, stretch);
                move(i - 1, stretch * -1.f);
            }
            if (!any_moved)
                break;
        }
        iterations += passes;
        const float after = span_error(result);
        const float bending = curve_residual(result, join, mm);
        float peak_turn = 0.f;
        for (unsigned i = 1; i < last; ++i)
            peak_turn = std::max(peak_turn, turning(at(i) - at(i - 1), at(i + 1) - at(i)));
        if (finish_joint ? (peak_turn > .732f || after > std::max(1.8f, initial_error + .48f)) :
            (after >= initial_error - .20f || peak_turn > .732f ||
             ((roof_only || initial_error < 4.5f) && bending > std::max(1.f, initial_bend) + .012f)))
            return false;
        for (unsigned i = 1; i <= last; ++i) {
            const auto p = at(i - 1), q = at(i);
            const float span = length(q - p);
            if (span < .045f * mm || (i > join && (span < 2.002f * mm || span > 26.f * mm)) ||
                (crosses_cavity(a, p, q) && !crosses_cavity(a, input[i - 1].sample.position, input[i].sample.position)))
                return false;
        }
        return true;
    };
    ShaftField shaft_field;
    const auto peer_zone = [&](Vec3f p) { return neck_zone(a, p) || lower_return_zone(a, p); };
    for (std::size_t i = d.guide_curve_count; i < count; ++i) {
        const auto path = fitted_path(i);
        for (unsigned j = fitted_join(i); j + 1 < path.size(); ++j) {
            const auto p = path[j].sample.position, q = path[j + 1].sample.position;
            if (!peer_zone(p) && !peer_zone(q))
                continue;
            const auto direction = unit(q - p);
            const auto samples = std::max(1u, unsigned(std::ceil(length(q - p) / (6.f * mm))));
            for (unsigned k = 0; k < samples; ++k) {
                const auto station = mix(p, q, (float(k) + .5f) / samples);
                if (peer_zone(station))
                    shaft_field[cell_at(station, 7.f * mm, false)].push_back({station, direction, d.curves[i].guide_curve_index});
            }
        }
    }
    has_plait = std::any_of(f.features.begin(), f.features.end(), [](const FeatureRegion &region) {
        return region.kind == FeatureKind::braid_lobe;
    });
    // A wide empty midline between two descending banks identifies a paired
    // tail silhouette independently of its fore-aft tilt and resolution.
    head = a.cranial.head_center;
    const float tail_slice = head.z - 3.2f * a.cranial.skull_radius;
    std::array<unsigned, 3> tail_banks{};
    for (std::size_t i = 0; i < d.guide_curve_count; ++i) {
        const auto path = fitted_path(i);
        for (unsigned j = fitted_join(i); j + 1 < path.size(); ++j) {
            const auto p = path[j].sample.position;
            const auto q = path[j + 1].sample.position;
            if (p.z < tail_slice || q.z >= tail_slice)
                continue;
            const float side = (mix(p, q, (p.z - tail_slice) / (p.z - q.z)).y - head.y) / a.cranial.skull_radius;
            ++tail_banks[side < -1.05f ? 0 : (side > 1.05f ? 2 : 1)];
            break;
        }
    }
    const auto tail_bank = std::min(tail_banks.front(), tail_banks.back());
    paired_tails = tail_bank >= 8 && tail_banks[1] * 8 <= tail_bank;
    const auto needs_envelope = [&](const DraftCurve &curve) {
        return curve.kind != CurveKind::conformal_undercoat && !curve.thin_tier && !keep_authored_path(curve);
    };
    const auto trim_retrace = [&](std::size_t i, std::vector<DraftPoint> &trimmed) {
        const auto &curve = d.curves[i];
        if (curve.braid_bundle >= 0 || curve.updo_region == MTG_UPDO_COIL)
            return;
        const auto span = final_path(i);
        const auto join = final_join(i);
        const auto cap = distal_retrace_cap(a, span, join, mm);
        if (cap + 1 < span.size()) {
            trimmed.assign(span.begin(), span.begin() + cap + 1);
            trimmed.back().stream_u = 1.f;
            extras[i].path.swap(trimmed);
            extras[i].join = join;
        }
    };
    std::vector<std::uint8_t> gpu_needs_cpu;
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    const bool prepare_gpu = count >= 4096u && gpu && gpu->supports_curve_fit();
    if (prepare_gpu) {
        parallel_ranges(count, o.thread_count, 128, [&](auto first, auto last) {
            std::vector<DraftPoint> trimmed;
            for (auto i = first; i < last; ++i)
                if (needs_envelope(d.curves[i]))
                    trim_retrace(i, trimmed);
        });

        std::vector<std::size_t> gpu_curve_indices;
        std::vector<GpuCurveDesc> gpu_descs;
        gpu_curve_indices.reserve(count);
        gpu_descs.reserve(count);
        std::uint32_t total_pts = 0u;
        for (std::size_t i = 0; i < count; ++i) {
            const auto &curve = d.curves[i];
            if (!needs_envelope(curve))
                continue;
            const auto span = final_path(i);
            const unsigned cur_join = final_join(i);
            const bool raised = raised_curve(f, curve);
            gpu_curve_indices.push_back(i);
            gpu_descs.push_back({total_pts, static_cast<std::uint32_t>(span.size()), cur_join, raised ? 1u : 0u});
            total_pts += static_cast<std::uint32_t>(span.size());
        }

        std::vector<Vec3f> positions(total_pts);
        parallel_ranges(gpu_descs.size(), o.thread_count, 256, [&](auto first, auto last) {
            for (auto k = first; k < last; ++k) {
                const auto span = final_path(gpu_curve_indices[k]);
                auto *dst = positions.data() + gpu_descs[k].offset;
                for (std::size_t j = 0; j < span.size(); ++j)
                    dst[j] = span[j].sample.position;
            }
        });

        std::vector<GpuCurveResult> out_res;
        if (gpu->fit_envelope_resident(gpu_descs, positions, out_res)) {
            gpu_needs_cpu.assign(count, 0u);
            parallel_ranges(gpu_descs.size(), o.thread_count, 256, [&](auto first, auto last) {
                std::vector<DraftPoint> cand;
                for (auto k = first; k < last; ++k) {
                    const auto ci = gpu_curve_indices[k];
                    const auto &r = out_res[k];
                    if ((r.packed & ((1u << 17) | gpu_replay_mask)) != 0u) {
                        gpu_needs_cpu[ci] = 1u;
                        continue;
                    }
                    if ((r.packed & (1u << 16)) == 0u)
                        continue;
                    extras[ci].silhouette_iters += (r.packed & 0xffffu);
                    if ((r.packed & (1u << 18)) == 0u)
                        continue;
                    const auto span = final_path(ci);
                    const unsigned join = gpu_descs[k].join;
                    cand.assign(span.begin(), span.end());
                    const auto *src = positions.data() + gpu_descs[k].offset;
                    for (std::size_t j = 0; j < cand.size(); ++j)
                        cand[j].sample.position = src[j];
                    if (r.initial_error < 4.5f) {
                        const float initial_bend = curve_residual(span, join, mm);
                        const float bending = curve_residual(cand, join, mm);
                        if (bending > std::max(1.f, initial_bend) + .012f)
                            continue;
                    }
                    extras[ci].path.swap(cand);
                    extras[ci].join = join;
                }
            });
            if (const char *v = std::getenv("MTG_GPU_VERBOSE"); v && v[0] == '1') {
                std::size_t cpu_fallbacks = 0, accepted = 0, active_n = 0;
                for (std::size_t k = 0; k < out_res.size(); ++k) {
                    if ((out_res[k].packed & ((1u << 17) | gpu_replay_mask)) != 0u) ++cpu_fallbacks;
                    if ((out_res[k].packed & (1u << 16)) != 0u) ++active_n;
                    if ((out_res[k].packed & (1u << 18)) != 0u) ++accepted;
                }
                const auto gs = this->gpu->stats();
                std::fprintf(stderr,
                    "[MTG-GPU] resident_envelope: upload=%.2fms total=%.2fms total_dispatches=%u fit_pass1=%.2fms/%u silhouettes=%.2fms/%u curves=%zu active=%zu valid=%zu cpu_fb=%zu\n",
                    gs.upload_ms, gs.dispatch_ms, gs.dispatches, gs.fit_pass1_ms, gs.fit_pass1_dispatches,
                    gs.silhouettes_ms, gs.silhouettes_dispatches, gpu_descs.size(), active_n, accepted, cpu_fallbacks);
                std::fflush(stderr);
            }
        }
    }
#else
    constexpr bool prepare_gpu = false;
#endif
    parallel_ranges(count, o.thread_count, 128, [&](auto first, auto last) {
        std::vector<DraftPoint> repaired, polished;
        for (auto i = first; i < last; ++i) {
            const auto &curve = d.curves[i];
            if (!needs_envelope(curve))
                continue;
            if (!prepare_gpu)
                trim_retrace(i, repaired);
            auto span = final_path(i);
            const unsigned cur_join = final_join(i);
            const bool raised = raised_curve(f, curve);
            auto &iterations = extras[i].silhouette_iters;
            if ((gpu_needs_cpu.empty() || gpu_needs_cpu[i]) &&
                fit_envelope(span, cur_join, raised, repaired, iterations)) {
                extras[i].path.assign(repaired.begin(), repaired.end());
                extras[i].join = cur_join;
                span = extras[i].path;
            }
            unsigned new_join = cur_join;
            if (polish_residual_angles(span, cur_join, polished, new_join, raised)) {
                extras[i].path = polished;
                extras[i].join = new_join;
                span = extras[i].path;
            }
            if (curve_residual(span, new_join, mm, false) > 1.f &&
                fit_envelope(span, new_join, raised, repaired, iterations, true)) {
                extras[i].path.assign(repaired.begin(), repaired.end());
                extras[i].join = new_join;
                span = extras[i].path;
            }
            if (!raised && curve.braid_bundle < 0 && curve.updo_region != MTG_UPDO_COIL) {
                if (reseat_crown_span(a, span, new_join, mm, repaired, new_join) ||
                    fit_envelope(span, new_join, raised, repaired, iterations, false, true)) {
                    extras[i].path.swap(repaired);
                    extras[i].join = new_join;
                    span = extras[i].path;
                }
                if (curve.updo_region >= 0)
                    continue;
                if (release_unsupported_tail(a, span, new_join, mm, repaired)) {
                    extras[i].path.swap(repaired);
                    extras[i].join = new_join;
                    span = extras[i].path;
                }
                if (release_folded_tip(a, span, new_join, mm, repaired)) {
                    extras[i].path.swap(repaired);
                    extras[i].join = new_join;
                    span = extras[i].path;
                }
            }
            // The observed distal turn belongs to the weave or tassel. Loose
            // hem shortening would undo the tracked rail after envelope fitting.
            if ((d.tracked_plaits && curve.braid_bundle >= 0) || curve.updo_region == MTG_UPDO_COIL ||
                curve.updo_region == MTG_UPDO_CAP)
                continue;
            if (!raised && !paired_tails && !has_plait && curve.braid_bundle < 0 && curve.updo_region < 0 &&
                continue_distal_tip(a, f, curve, span, new_join, mm, repaired)) {
                extras[i].path.swap(repaired);
                extras[i].join = new_join;
                span = extras[i].path;
            }
            if (!raised && curve.braid_bundle < 0 && curve.updo_region < 0 &&
                (release_isolated_neck(a, curve, span, new_join, mm, shaft_field, repaired) ||
                 release_sparse_return(a, curve, span, new_join, mm, shaft_field, repaired))) {
                extras[i].path.swap(repaired);
                extras[i].join = new_join;
                span = extras[i].path;
            }
            ArcStations terminal;
            terminal.set(span);
            const float phase = curve.kind == CurveKind::macro_guide ? .5f : curve.flyaway_key;
            const auto cut = ahoge_return_cut(a, f, curve, span, new_join);
            float cap;
            if (cut) {
                const auto j = std::size_t(cut->station);
                cap = std::lerp(terminal.distance[j], terminal.distance[j + 1], cut->station - float(j));
            } else {
                cap = closed_return_station(a, span, terminal, new_join, raised, mm, phase);
            }
            if ((!cut && open_compact_crown_return(a, curve, span, terminal, new_join, mm, repaired)) ||
                (cap < terminal.distance.back() && trim_free_tip(span, terminal, new_join, cap, mm, repaired, cut.has_value()))) {
                extras[i].path.swap(repaired);
                extras[i].join = new_join;
                span = extras[i].path;
            }
            if (release_compact_crest(a, curve, span, new_join, mm, repaired)) {
                extras[i].path.swap(repaired);
                extras[i].join = new_join;
                span = extras[i].path;
            }
            if (!raised && bed_short_crown_tip(a, curve, span, new_join, mm, repaired)) {
                extras[i].path.swap(repaired);
                extras[i].join = new_join;
                span = extras[i].path;
            }
            if ((raised && (round_terminal_crest(a, curve, span, new_join, mm, repaired) ||
                            fair_raised_crest(a, curve, span, new_join, mm, repaired))) ||
                (!raised && feather_terminal(a, curve, span, fitted_path(curve.guide_curve_index), new_join, mm, has_plait, paired_tails, repaired))) {
                extras[i].path.swap(repaired);
                extras[i].join = new_join;
            }
        }
    });
    for (std::size_t i = 0; i < count; ++i) {
        // Each row has a single writer. Count attempted passes even if the
        // proposal was later rejected, and each active curve only once.
        refine_diagnostics.silhouette_curves_active += extras[i].silhouette_iters != 0;
        refine_diagnostics.silhouette_iters_total += extras[i].silhouette_iters;
        if (extras[i].path.empty())
            continue;
        if (i >= d.guide_curve_count) {
            const auto updated = points - fitted_path(i).size() + extras[i].path.size();
            if (updated <= point_budget || updated <= points)
                points = updated;
            else
                extras[i].path.clear();
        }
    }
}

void RootedRefinement::resolve_sampling() {
    // Hard constraints are resolved after the optional silhouette edits and
    // their point budget. The parent and guide counts are fixed at this stage.
    parallel_ranges(count, o.thread_count, 96, [&](auto first, auto last) {
        std::vector<DraftPoint> finished, polished;
        for (auto i = first; i < last; ++i) {
            if (d.curves[i].authored_shell_entry)
                continue; // Gap geometry has its own sampling and support checks.
            auto &extra = extras[i];
            auto path = extra.path.empty() ? fitted_path(i) : std::span<const DraftPoint>(extra.path);
            unsigned join = extra.path.empty() ? fitted_join(i) : extra.join;
            const auto &curve = d.curves[i];
            if (!a.scalp.is_explicit && !curve.thin_tier && curve.kind != CurveKind::conformal_undercoat &&
                !raised_curve(f, curve) && !f.relief_lobe(curve.source_component) &&
                fair_launch(a, path, join, mm, polished)) {
                extra.path.swap(polished);
                extra.join = join;
                path = extra.path;
            }
            if (join > max_gather_controls && !a.scalp.is_explicit && !a.explicit_head) {
                // A dense recovery span may carry more interior witnesses
                // than the bind prefix permits. Remove only redundant ones.
                polished.assign(path.begin(), path.end());
                while (join > max_gather_controls) {
                    float best = .745f;
                    unsigned drop = 0;
                    const auto at = [&](unsigned k) { return polished[k].sample.position; };
                    for (unsigned k = 1; k < join; ++k) {
                        const float angle =
                            std::min(k > 1 ? geodesic_detail::turn_cos(at(k - 2), at(k - 1), at(k + 1)) : 1.f,
                                     geodesic_detail::turn_cos(at(k - 1), at(k + 1), at(k + 2)));
                        if (angle > best && !crosses_part(a, at(k - 1), at(k + 1)) &&
                            scalp_approach_supported(a, at(k - 1), at(k + 1))) {
                            best = angle;
                            drop = k;
                        }
                    }
                    if (!drop)
                        break;
                    polished.erase(polished.begin() + drop);
                    --join;
                }
                extra.join = join;
                extra.path.swap(polished);
                path = extra.path;
            }
            if (sampling_fault(path, join, mm).error == 0.f)
                continue;
            const auto solve = [&](std::span<const DraftPoint> candidate, unsigned departure) {
                if (sampling_fault(candidate, departure, mm).error == 0.f) {
                    finished.assign(candidate.begin(), candidate.end());
                } else if (!finish_sampling(a, candidate, departure, mm, finished)) {
                    if (candidate.size() > max_curve_controls ||
                        !polish_residual_angles(candidate, departure, polished, departure, raised_curve(f, d.curves[i])))
                        return false;
                    if (sampling_fault(polished, departure, mm).error == 0.f)
                        finished.swap(polished);
                    else if (!finish_sampling(a, polished, departure, mm, finished))
                        return false;
                }
                // Recovery from the dense rooted rail still has to fit the Auto control budget.
                if (!a.scalp.is_explicit && (finished.size() > max_curve_controls ||
                    (!a.explicit_head && departure > max_gather_controls)))
                    return false;
                extra.path.swap(finished);
                extra.join = departure;
                return true;
            };
            if (solve(path, join))
                continue;
            if (!extra.path.empty() && solve(fitted_path(i), fitted_join(i)))
                continue;
            // The pre-edit rooted span has the same pin and authored lock.
            // It provides a second fit when a later edit overconstrains the
            // scalp exit or a very tight bend.
            const auto original = path_of(curve);
            if (solve(original, curve.scalp_gather_end))
                continue;
            std::vector<DraftPoint> shifted;
            bool matched = false;
            if (const auto found = siblings.find({curve.lock_id, curve.source_component}); found != siblings.end()) {
                const auto start = path[join].sample.position;
                std::vector<std::pair<float, unsigned>> candidates;
                for (const auto row : found->second) {
                    if (row == i || d.curves[row].kind == CurveKind::conformal_undercoat)
                        continue;
                    const auto donor = fitted_path(row);
                    const auto d0 = start - donor[fitted_join(row)].sample.position;
                    const auto d1 = path.back().sample.position - donor.back().sample.position;
                    candidates.emplace_back(dot(d0, d0) + dot(d1, d1), row);
                }
                std::sort(candidates.begin(), candidates.end());
                const auto attempts = std::min(candidates.size(), std::size_t(12));
                for (std::size_t k = 0; k < attempts; ++k) {
                    const auto row = candidates[k].second;
                    if (align_with_sibling(a, path, join, fitted_path(row), fitted_join(row), mm, false, shifted) &&
                        solve(shifted, fitted_join(row))) {
                        matched = true;
                        break;
                    }
                }
            }
            if (matched)
                continue;
            const auto fault = sampling_fault(path, join, mm);
            if (fault.station > join + 1 && fault.station + 5 >= path.size()) {
                polished.assign(path.begin(), path.begin() + fault.station);
                if (polished.size() >= join + 2) {
                    polished.back().radius = path.back().radius;
                    polished.back().stream_u = 1.f;
                    if (sampling_fault(polished, join, mm).error == 0.f) {
                        extra.path.swap(polished);
                        extra.join = join;
                    }
                }
            }
        }
    });
    parallel_ranges(count, o.thread_count, 96, [&](auto first, auto last) {
        std::vector<DraftPoint> reseated;
        for (auto i = first; i < last; ++i) {
            const auto &curve = d.curves[i];
            if (keep_authored_path(curve) || raised_curve(f, curve) || curve.braid_bundle >= 0 || curve.updo_region >= 0)
                continue;
            auto &extra = extras[i];
            const auto path = extra.path.empty() ? fitted_path(i) : std::span<const DraftPoint>(extra.path);
            const unsigned join = extra.path.empty() ? fitted_join(i) : extra.join;
            unsigned departure = join;
            if (reseat_unsupported_return(a, path, path_of(curve), join, mm, reseated, departure) &&
                sampling_fault(reseated, departure, mm).error == 0.f) {
                extra.path.swap(reseated);
                extra.join = departure;
            }
        }
    });
    // A folded launch can make the local boundary conditions incompatible.
    // Refit that slot from a nearby lane in the same measured lock. This
    // fallback still reconciles an actual pin and validates every new chord.
    std::vector<std::size_t> unresolved;
    for (std::size_t row = 0; row < count; ++row)
        if (sampling_fault(final_path(row), final_join(row), mm).error > 0.f)
            unresolved.push_back(row);
    refine_diagnostics.sampling_unresolved_count = unresolved.size();
    if (unresolved.empty())
        return;

    // Only fault-free paths can donate. The scan above certified every row
    // outside unresolved; a repaired row becomes eligible at its *new* root
    // before the next query, just as in the original sequential search.
    const float pitch = 13.f * mm;
    std::unordered_map<CellKey, std::vector<std::size_t>, CellHasher> donors;
    const auto index_donor = [&](std::size_t id) {
        const auto &c = d.curves[id];
        if (!c.authored_shell_entry && c.kind != CurveKind::conformal_undercoat)
            donors[cell_at(final_path(id).front().sample.position, pitch, false)].push_back(id);
    };
    auto fault = unresolved.begin();
    for (std::size_t id = 0; id < count; ++id) {
        if (fault != unresolved.end() && id == *fault)
            ++fault;
        else
            index_donor(id);
    }
    std::vector<DraftPoint> alternate;
    std::vector<std::pair<float, std::size_t>> candidates;
    for (const auto row : unresolved) {
        auto &curve = d.curves[row];
        const auto path = final_path(row);
        const auto join = final_join(row);
        if (keep_authored_path(curve)) {
            ++d.unresolved_sampling_curves;
            continue;
        }
        const auto mid = at_stream(path, .55f).sample.position;
        candidates.clear();
        const auto score_donor = [&](std::size_t id) {
            const auto &near = d.curves[id];
            if (near.source_component != curve.source_component || near.braid_bundle != curve.braid_bundle ||
                near.updo_region != curve.updo_region || near.stem_routed != curve.stem_routed)
                return;
            const auto donor = final_path(id);
            const float root_gap = length(path.front().sample.position - donor.front().sample.position) / mm;
            const float tip_gap = length(path.back().sample.position - donor.back().sample.position) / mm;
            if (root_gap > 12.f || tip_gap > 21.f)
                return;
            const float center_gap = length(mid - at_stream(donor, .55f).sample.position) / mm;
            if (center_gap > 17.f)
                return;
            const float score = root_gap + 1.4f * tip_gap + 1.7f * center_gap +
                (curve.lock_id == near.lock_id ? 0.f : 4.f) + (curve.feature == near.feature ? 0.f : 6.f);
            candidates.emplace_back(score, id);
        };
        // The 12 mm root cutoff is mandatory, unlike the lock penalty. Pad
        // the search box for float rounding and score all locks together.
        // No donor outside this box could pass the original gap tests.
        const auto root = path.front().sample.position;
        const Vec3f pad{pitch, pitch, pitch};
        const auto lo = cell_at(root - pad, pitch, false), hi = cell_at(root + pad, pitch, false);
        for (int z = lo.z; z <= hi.z; ++z)
            for (int y = lo.y; y <= hi.y; ++y)
                for (int x = lo.x; x <= hi.x; ++x) {
                    const auto bucket = donors.find({x, y, z, 0});
                    if (bucket == donors.end())
                        continue;
                    refine_diagnostics.sampling_donor_candidates_checked += bucket->second.size();
                    for (const auto id : bucket->second)
                        score_donor(id);
                }
        // Lexicographic (score, original row) makes traversal order irrelevant.
        std::sort(candidates.begin(), candidates.end());
        bool recovered = false;
        for (const auto &[score, id] : candidates) {
            const auto donor = final_path(id);
            if (align_with_sibling(a, path, join, donor, final_join(id), mm, false, alternate) &&
                sampling_fault(alternate, final_join(id), mm).error == 0.f) {
                extras[row].path.swap(alternate);
                extras[row].join = final_join(id);
                recovered = true;
                break;
            }
        }
        if (recovered) {
            index_donor(row);
            continue;
        }
        if (!a.scalp.is_explicit && a.explicit_head && a.explicit_head->closed_oriented) {
            // Keep the follicle at its authored scalp coordinate.
            ++d.unresolved_sampling_curves;
            continue;
        }
        for (const auto &[score, id] : candidates) {
            const auto &near = d.curves[id];
            const auto donor = final_path(id);
            const auto start = donor.front().sample.position;
            const auto direction = unit(donor[1].sample.position - start);
            const auto normal = donor.front().sample.outward;
            const Vec3f lateral{direction.y * normal.z - direction.z * normal.y,
                                direction.z * normal.x - direction.x * normal.z,
                                direction.x * normal.y - direction.y * normal.x};
            const auto seed = start + unit(lateral) * (.28f * mm);
            std::optional<ScalpPin> root_pin;
            if (a.scalp.is_explicit) {
                if (curve.pin.triangle < 0 || near.pin.triangle < 0)
                    continue;
                const auto island = a.scalp.face_binding[curve.pin.triangle].island;
                if (a.scalp.face_binding[near.pin.triangle].island != island)
                    continue;
                const auto hit = project_explicit_scalp(a.scalp, seed, .7f * mm,
                    {island, face_normal(a.scalp.mesh, near.pin.triangle), .65f, a.frame.scene_mm(.06f)});
                if (hit)
                    root_pin = hit->pin;
            } else {
                root_pin = pin_to_scalp(a.scalp, seed);
            }
            if (!root_pin)
                continue;
            const auto root = scalp_pin_position(a.scalp, *root_pin);
            const auto radial = a.scalp.is_explicit ? face_normal(a.scalp.mesh, root_pin->triangle)
                                                    : unit(root - a.cranial.head_center);
            const auto origin = a.scalp.is_explicit ? root : root - radial * (.33f * mm);
            if (!ray_cast(a.mesh, a.exterior_bvh, origin, radial, .63f * a.cranial.skull_radius))
                continue;
            alternate.assign(donor.begin(), donor.end());
            const auto departure = final_join(id);
            bool clear = true;
            for (unsigned j = 0; j < alternate.size(); ++j) {
                auto &point = alternate[j];
                const float u = point.stream_u;
                point.sample.position = a.scalp.is_explicit && j == 0 ? root :
                    point.sample.position + (root - start) * (1.f - ease(u / .14f));
                point.radius = at_stream(path, u).radius;
                if (j && (crosses_cavity(a, alternate[j - 1].sample.position, point.sample.position) ||
                          open_head_edit_blocked(a, point.sample.position))) {
                    clear = false;
                    break;
                }
            }
            if (!clear || sampling_fault(alternate, departure, mm).error > 0.f)
                continue;
            curve.pin = *root_pin;
            curve.attachment_component = near.attachment_component;
            extras[row].path.swap(alternate);
            extras[row].join = departure;
            recovered = true;
            break;
        }
        if (!recovered && !a.scalp.is_explicit && !curve.stem_routed && curve.braid_bundle < 0 &&
            curve.updo_region < 0 && curve.kind != CurveKind::conformal_undercoat && !curve.thin_tier &&
            path.back().sample.position.z < head.z - 1.65f * a.cranial.skull_radius) {
            // Retry the narrower silhouette only after the preserved hook has exhausted
            // the normal sampling repairs. The existing scalp pin stays on this lane.
            CurveRefiner refit(a, g);
            std::vector<DraftPoint> original, feathered;
            auto departure = refit.run(curve, path_of(curve), fit_spacing, reference[row], original, false);
            if (feather_terminal(a, curve, original, fitted_path(curve.guide_curve_index), departure, mm,
                                 has_plait, paired_tails, feathered, false))
                original.swap(feathered);
            if (sampling_fault(original, departure, mm).error > 0.f &&
                finish_sampling(a, original, departure, mm, alternate) && alternate.size() <= max_curve_controls)
                original.swap(alternate);
            if (original.size() <= max_curve_controls && sampling_fault(original, departure, mm).error == 0.f) {
                extras[row].path.swap(original);
                extras[row].join = departure;
                recovered = true;
            }
        }
        if (recovered)
            index_donor(row);
        else
            ++d.unresolved_sampling_curves;
    }
}

// Snapshot the continued guide rails. Neither the CSR spans nor the guide
// field are changed while proposals are scored. A crossed pair separates in
// depth; averaging two opposed tangents would instead collapse the ribbon.
void RootedRefinement::align_families() {
    if (a.scalp.is_explicit)
        return;
    const auto guides = d.guide_curve_count;
    const float pitch = 4.f * mm;
    struct Edge {
        unsigned row, j;
        Vec3f mid, dir;
    };
    std::unordered_map<CellKey, std::vector<Edge>, CellHasher> field;
    const auto bank = [&](Vec3f p) { return a.parting.split() && a.parting.distance(p) > 0.f; };
    const auto editable = [&](const DraftCurve &c) {
        return !keep_authored_path(c) && !c.thin_tier && c.braid_bundle < 0 && c.updo_region <= MTG_UPDO_CAP &&
               !raised_curve(f, c) && length(c.plume_width_axis) < .5f;
    };
    for (unsigned i = 0; i < guides; ++i) {
        if (!editable(d.curves[i]))
            continue;
        const auto p = final_path(i);
        for (unsigned j = final_join(i); j + 1 < p.size(); ++j) {
            const auto x = p[j].sample.position, y = p[j + 1].sample.position;
            const auto mid = mix(x, y, .5f);
            if (!crown_sheet_zone(a, mid))
                continue;
            auto &cell = field[cell_at(mid, pitch, bank(mid))];
            if (cell.size() < 24)
                cell.push_back({i, j, mid, unit(y - x)});
        }
    }
    struct Correction {
        std::vector<Vec3f> motion;
        std::size_t keep{};
    };
    std::vector<Correction> corrections(guides);
    const auto &snapshot = std::as_const(field);
    const auto accept = [&](std::span<const DraftPoint> path, unsigned join, const std::vector<Vec3f> &motion,
                            std::vector<DraftPoint> &trial) {
        trial.assign(path.begin(), path.end());
        for (unsigned j = join + 1; j < path.size(); ++j) {
            const auto x = path[j].sample.position;
            const auto y = x + motion[j];
            const auto from = trial[j - 1].sample.position;
            if (length(motion[j]) + length(motion[j - 1]) < .001f * mm)
                continue;
            const float gap = length(y - from);
            if (gap < 2.f * mm || gap > 26.f * mm || crosses_part(a, x, y) || crosses_part(a, from, y) ||
                crosses_cavity(a, from, y) || open_head_edit_blocked(a, y) ||
                (a.explicit_head &&
                 (!explicit_head_clear(a, y, trial[j].radius + .055f * mm) ||
                  !explicit_head_clear(a, mix(from, y, .5f), trial[j].radius + .055f * mm))) ||
                !exterior_edit_supported(a, from, y, mm, false))
                return false;
            trial[j].sample.position = y;
        }
        for (unsigned j = join; j + 1 < trial.size(); ++j)
            if (geodesic_detail::turn_cos(trial[j - 1].sample.position, trial[j].sample.position,
                                          trial[j + 1].sample.position) < .7432f)
                return false;
        return curve_residual(trial, join, mm) <= std::max(1.f, curve_residual(path, join, mm) + .004f);
    };
    parallel_ranges(guides, o.thread_count, 64, [&](auto first, auto last) {
        std::vector<DraftPoint> trial;
        std::vector<Vec3f> delta;
        for (auto i = first; i < last; ++i) {
            const auto &c = d.curves[i];
            const auto p = final_path(i);
            const auto join = final_join(i);
            auto &edit = corrections[i];
            edit.keep = geodesic_detail::crown_return_end(a, c, p);
            if (!editable(c) || join < 1)
                continue;
            delta.assign(p.size(), {});
            bool changed = false;
            for (unsigned j = join + 1; j + 1 < p.size(); ++j) {
                const auto x = p[j].sample.position, y = p[j + 1].sample.position;
                const auto mid = mix(x, y, .5f);
                if (!crown_sheet_zone(a, mid))
                    continue;
                const auto it = snapshot.find(cell_at(mid, pitch, bank(mid)));
                if (it == snapshot.end())
                    continue;
                const auto dir = unit(y - x), normal = p[j].sample.outward;
                const auto side = unit(cross(normal, dir));
                Vec3f push{};
                for (const auto &edge : it->second) {
                    const auto &peer = d.curves[edge.row];
                    if (edge.row == i || peer.foreground_tier != c.foreground_tier || peer.updo_region != c.updo_region)
                        continue;
                    const float alignment = dot(dir, edge.dir);
                    const auto offset = mid - edge.mid;
                    const auto other = final_path(edge.row);
                    if (alignment < .1f && alignment > -.86f) {
                        const auto axis = unit(cross(dir, edge.dir));
                        const float depth = dot(offset, axis);
                        const float along = dot(offset, dir - edge.dir * alignment) / (1.f - alignment * alignment);
                        const float across = dot(offset, edge.dir) - along * alignment;
                        if (std::abs(depth) < .85f * mm && std::abs(along) < .55f * length(y - x) &&
                            std::abs(across) <
                                .55f * length(other[edge.j + 1].sample.position - other[edge.j].sample.position))
                            push = push + axis * std::copysign(.85f * mm - std::abs(depth), depth);
                    } else if (alignment > .7f && peer.source_component == c.source_component) {
                        const auto before = p[j - 1].sample.position - other[edge.j - 1].sample.position;
                        if (dot(before, side) * dot(offset, side) < 0.f && length(before) < pitch)
                            push = push + side * std::clamp(dot(before - offset, side), -mm, mm);
                    }
                }
                if (length(push) < .04f * mm)
                    continue;
                push = unit(push) * std::min(.65f * mm, .65f * length(push));
                for (unsigned k = std::max(join + 1, j - 1); k <= j + 2 && k + 1 < p.size(); ++k)
                    delta[k] = delta[k] + push * (k == j || k == j + 1 ? .82f : .32f);
                changed = true;
            }
            if (changed) {
                for (auto &move : delta)
                    move = unit(move) * std::min(.82f * mm, length(move));
                if (accept(p, join, delta, trial))
                    edit.motion = delta;
            }
        }
    });
    // The original master span remains readable until its last follower is
    // processed. Transport at homologous bind stations only in the same bank.
    const auto apply = [&](std::size_t i, bool guide, std::vector<DraftPoint> &trial, std::vector<Vec3f> &motion) {
        const auto &c = d.curves[i];
        const auto master = unsigned(c.guide_curve_index);
        const auto p = final_path(i);
        const auto join = final_join(i);
        const auto &edit = corrections[master];
        const auto end = guide ? edit.keep : geodesic_detail::crown_return_end(a, c, p);
        bool moved = false;
        if (!edit.motion.empty() && editable(c) && join > 0) {
            if (guide) {
                trial.assign(p.begin(), p.end());
                for (unsigned j = join + 1; j + 1 < p.size(); ++j)
                    trial[j].sample.position = trial[j].sample.position + edit.motion[j];
                moved = true;
            } else {
                const auto donor = final_path(master);
                motion.assign(p.size(), {});
                unsigned k = 1;
                for (unsigned j = join + 1; j + 1 < p.size(); ++j) {
                    while (k + 1 < donor.size() && donor[k].stream_u < p[j].stream_u)
                        ++k;
                    const float u = std::clamp((p[j].stream_u - donor[k - 1].stream_u) /
                                                   std::max(1e-8f, donor[k].stream_u - donor[k - 1].stream_u),
                                               0.f, 1.f);
                    const auto station = mix(donor[k - 1].sample.position, donor[k].sample.position, u);
                    if (length(p[j].sample.position - station) < 8.f * mm &&
                        bank(station) == bank(p[j].sample.position)) {
                        motion[j] = mix(edit.motion[k - 1], edit.motion[k], u);
                        moved |= length(motion[j]) > .001f * mm;
                    }
                }
                moved = moved && accept(p, join, motion, trial);
            }
        }
        const bool cut = end >= std::max(4u, join + 2) && end < p.size();
        if (!cut && !moved)
            return;
        if (!moved)
            trial.assign(p.begin(), p.end());
        if (cut) {
            trial[end - 1].radius = p.back().radius;
            trial.resize(end);
            // The gather is the common guide/follower station. Only the
            // surviving exterior interval should consume the freed range.
            const float entry = trial[join].stream_u;
            const float span = trial.back().stream_u - entry;
            for (std::size_t j = join + 1; j < end; ++j)
                trial[j].stream_u = std::lerp(entry, 1.f, (trial[j].stream_u - entry) / span);
            trial.back().stream_u = 1.f;
        }
        extras[i].join = join;
        extras[i].path.swap(trial);
    };
    for (const bool guide : {false, true}) {
        parallel_ranges(guide ? guides : count - guides, o.thread_count, 128, [&](auto first, auto last) {
            std::vector<DraftPoint> trial;
            std::vector<Vec3f> motion;
            for (auto i = first; i < last; ++i)
                apply(guide ? i : i + guides, guide, trial, motion);
        });
    }
}

// A certified shell entry fixes the buried prefix, not the free tip.
// Compare arms over physical arc lengths so a dense lip and a gradual
// reversal are detected independently of the number of controls.
unsigned frontal_return_end(const SourceAnalysis &a, const DraftCurve &curve,
                            std::span<const DraftPoint> path, const ArcStations &arc) {
    const auto end = unsigned(path.size() - 1);
    const auto join = curve.scalp_gather_end;
    const auto r = a.cranial.skull_radius;
    const auto head = a.cranial.head_center;
    const auto at = [&](unsigned i) { return path[i].sample.position; };
    for (unsigned j = join + 1; j < end; ++j) {
        const auto p = at(j);
        if (p.z > at(j - 1).z || p.z >= at(j + 1).z || p.x < head.x + .2f * r || p.z >= head.z ||
            arc.distance[j] - arc.distance[join] < .12f * r)
            continue;
        const auto before = arc.sample_at(path, std::max(arc.distance[join], arc.distance[j] - .35f * r));
        const auto after = arc.sample_at(path, std::min(arc.distance.back(), arc.distance[j] + .35f * r));
        const auto incoming = p - before.sample.position, outgoing = after.sample.position - p;
        if (incoming.z < -.08f * r && outgoing.z > .025f * r &&
            dot(unit(incoming), unit(outgoing)) < -.40f)
            return j;
    }
    return end;
}

void RootedRefinement::reseat_and_pack(bool head_groom) {
    // Retain local coverage where a recessed shell patch falls between the
    // refined lanes. Move a few nearby filaments through that measured patch
    // while keeping their roots, handoff tangents, and lock silhouettes.
    struct SeamStation { std::uint32_t row, edge; Vec3f position; float t; };
    const float r = a.cranial.skull_radius;
    const float pitch = 7.7f * mm;
    const auto relative = [&](Vec3f p) { return (p - a.cranial.head_center) * (1.f / r); };
    const auto rear = [](Vec3f q) {
        return q.x < -.77f && q.z > -1.31f && q.z < .75f && std::abs(q.y) < .54f;
    };
    const auto crown_seam = [&](Vec3f p, Vec3f q) {
        return q.z > .68f && q.z < 1.48f && std::hypot(q.x, q.y) < 1.04f &&
            (a.parting.split() ? std::abs(a.parting.distance(p)) < .32f * r : std::abs(q.y) < .30f);
    };
    struct SeamEdge {
        std::uint32_t row, edge;
        bool operator==(const SeamEdge &) const = default;
    };
    std::unordered_map<CellKey, std::vector<SeamEdge>, CellHasher> shafts;
    shafts.reserve(std::min<std::size_t>(count, 8192));
    const float relief_pitch = 3.6f * mm;
    const auto relief = [&](ComponentId component) {
        return !a.scalp.is_explicit && !a.explicit_head && f.relief_lobe(component);
    };
    const auto index_shaft = [&](std::size_t i, bool mounted, unsigned first_edge, std::size_t point_end, bool moved) {
        const auto path = final_path(i);
        for (unsigned j = first_edge; j + 1 < point_end; ++j) {
            const auto x = path[j].sample.position, y = path[j + 1].sample.position;
            const auto mid = mix(x, y, .5f);
            const auto q = relative(mid);
            if (!mounted && !rear(q) && !crown_seam(mid, q))
                continue;
            const auto stations = std::max(1u, unsigned(std::ceil(length(y - x) / (2.2f * mm))));
            for (unsigned step = 0; step <= stations; ++step) {
                const auto t = float(step) / stations;
                const auto at = mix(x, y, t);
                auto &cell = shafts[cell_at(at, mounted ? relief_pitch : pitch, mounted)];
                // A moved edge needs a reference in each newly entered cell.
                // Keep the original donor sample intact for later commits.
                if (moved) {
                    if (std::none_of(cell.begin(), cell.end(), [&](SeamEdge e) { return e.row == i && e.edge == j; }))
                        cell.push_back({std::uint32_t(i), j});
                } else if (cell.size() < (mounted ? 96u : 48u)) {
                    cell.push_back({std::uint32_t(i), j});
                } else {
                    // Rotate the bounded sample through the occupied cell.
                    // This retains contributions across multiple locks.
                    const auto slot = (std::uint32_t(i) * 3299u + j * 3511u + step * 3019u) % 103u;
                    if (slot < cell.size())
                        cell[slot] = {std::uint32_t(i), j};
                }
            }
        }
    };
    for (std::size_t i = d.guide_curve_count; i < count; ++i) {
        const auto &curve = d.curves[i];
        const bool mounted = curve.braid_bundle >= 0 && relief(curve.source_component);
        if (keep_authored_path(curve) || (curve.braid_bundle >= 0 && !mounted) || curve.updo_region == MTG_UPDO_COIL ||
            curve.thin_tier || raised_curve(f, curve))
            continue;
        index_shaft(i, mounted, final_join(i) + 1, final_path(i).size(), false);
    }
    // Sampling one edge at several stations can repeat it within a cell.
    // Compact only after bounded donor selection, preserving first-visit
    // order. Both coverage and a successful move count a row only once.
    for (auto &[key, edges] : shafts)
        edges.erase(std::unique(edges.begin(), edges.end()), edges.end());
    std::vector<std::uint8_t> reseated(count);
    std::unordered_map<CellKey, unsigned, CellHasher> filled;
    std::vector<DraftPoint> seam;
    const auto shell_pitch = 1.8f * mm;
    const auto max_reseat = std::min(std::size_t(1050), (count - d.guide_curve_count) / 24);
    std::array<std::size_t, 2> stitched{};
    // Small relief components are poorly represented by the global shell
    // cloud. Include their outward face centers in the same coverage pass.
    std::vector<SurfaceSample> relief_samples;
    if (!a.explicit_head && !a.scalp.is_explicit && !f.relief_axes.empty()) {
        for (std::size_t k=0; k<a.faces.size(); ++k) {
            const auto &face = a.faces[k];
            if (!relief(face.component) || face.classification != FaceClass::exterior)
                continue;
            const SurfaceRef ref{FaceId(k),{1.f/3,1.f/3,1.f/3}};
            const auto x = geodesic_detail::position(a,ref);
            if (dot(unit(relative(x)),face.normal) > .2f)
                relief_samples.push_back({x,face.normal,ref});
        }
    }
    const std::size_t total_samples = relief_samples.size() + a.exterior_cloud.samples.size();
    const auto sample_at = [&](std::size_t k) -> const SurfaceSample & {
        return k < relief_samples.size() ? relief_samples[k] : a.exterior_cloud.samples[k - relief_samples.size()];
    };
    struct CandidateSample {
        std::size_t k{};
        ComponentId component{invalid_id};
        bool mounted{};
        bool back{};
        bool allow_cross_component{};
        CellKey cell{};
        Vec3f target{};
        std::vector<std::pair<float, SeamStation>> neighbors;
    };
    std::vector<CandidateSample> candidates(total_samples);
    const auto &shafts_ro = std::as_const(shafts);
    // Cell entries identify edges. Their current endpoints come from final_path,
    // including after a previous sample has moved a shaft into or out of range.
    const auto visit_edges = [&](const CandidateSample &cand, auto &&visit) {
        const auto cell = cand.cell;
        for (int z = -1; z <= 1; ++z)
            for (int y = -1; y <= 1; ++y)
                for (int x = -1; x <= 1; ++x) {
                    const auto found = shafts_ro.find({cell.x + x, cell.y + y, cell.z + z, cand.mounted});
                    if (found == shafts_ro.end())
                        continue;
                    for (const auto &site : found->second) {
                        if (!cand.allow_cross_component && d.curves[site.row].source_component != cand.component)
                            continue;
                        const auto path = final_path(site.row);
                        const auto left = path[site.edge].sample.position;
                        const auto chord = path[site.edge + 1].sample.position - left;
                        const auto t = std::clamp(dot(cand.target - left, chord) / std::max(1e-20f, dot(chord, chord)), 0.f, 1.f);
                        const auto on_edge = left + chord * t;
                        if (!visit(SeamStation{site.row, site.edge, on_edge, t}, length(cand.target - on_edge), path, chord))
                            return;
                    }
                }
    };
    const auto coverage_radius = [&](bool mounted) { return (mounted ? 1.42f : .94f) * mm; };
    parallel_ranges(total_samples, o.thread_count, 256, [&](std::size_t first_k, std::size_t last_k) {
        for (std::size_t k = first_k; k < last_k; ++k) {
            const auto &sample = sample_at(k);
            const auto q = relative(sample.position);
            const auto component = a.faces[sample.ref.face].component;
            const bool mounted = relief(component) && dot(unit(q), sample.normal) > .2f;
            const bool back = rear(q) && sample.normal.x < -.35f;
            const bool crown = !mounted && crown_seam(sample.position, q);
            if ((!mounted && !back && (!crown || sample.normal.z < .27f)) ||
                aperture_zone(a, sample.position))
                continue;
            auto &out_c = candidates[k];
            out_c.k = k;
            out_c.component = component;
            out_c.mounted = mounted;
            out_c.back = back;
            out_c.allow_cross_component = mounted || crown;
            out_c.cell = cell_at(sample.position, mounted ? relief_pitch : pitch, mounted);
            out_c.target = sample.position - sample.normal * (.24f * mm);
            auto &neighbors = out_c.neighbors;
            visit_edges(out_c, [&](SeamStation site, float gap, auto path, Vec3f chord) {
                if (gap < coverage_radius(mounted) || gap > (back ? 8.4f : 6.1f) * mm ||
                    dot(path[site.edge].sample.outward, sample.normal) < (mounted ? -.05f : .43f) ||
                    (back && std::abs(chord.z) < .33f * length(chord)))
                    return true;
                const float penalty = d.curves[site.row].kind == CurveKind::conformal_undercoat ? 0.f : .35f * mm;
                neighbors.emplace_back(gap + penalty, site);
                return true;
            });
            if (neighbors.empty())
                continue;
            std::stable_sort(neighbors.begin(), neighbors.end(), [](const auto &x, const auto &y) { return x.first < y.first; });
        }
    });
    // Coverage changes after each committed move. Check only the spans
    // that survive the ordered CPU geometry and residual tests.
    std::vector<std::size_t> covered_at(count, total_samples);
    ArcStations arc;
    for (const auto &cand : candidates) {
        if (cand.neighbors.empty())
            continue;
        const auto &sample = sample_at(cand.k);
        if (stitched[0] >= max_reseat && stitched[1] >= max_reseat)
            break;
        const auto component = cand.component;
        const bool mounted = cand.mounted;
        const bool back = cand.back;
        if (stitched[back] >= max_reseat)
            continue;
        const auto tile = cell_at(sample.position, shell_pitch, false);
        if (const auto seen = filled.find(tile); seen != filled.end() && seen->second >= 12)
            continue;
        const auto target = cand.target;
        const unsigned threshold = mounted ? 2u : 8u;
        unsigned covered = 0;
        visit_edges(cand, [&](SeamStation site, float gap, auto, Vec3f) {
            if (gap < coverage_radius(mounted) && covered_at[site.row] != cand.k) {
                covered_at[site.row] = cand.k;
                ++covered;
            }
            return covered < threshold;
        });
        if (covered >= threshold)
            continue;
        unsigned accepted = 0;
        for (const auto &neighbor : cand.neighbors) {
            const auto &site = neighbor.second;
            if (reseated[site.row])
                continue;
            const auto path = final_path(site.row);
            const auto join = final_join(site.row);
            arc.set(path);
            const float station = std::lerp(arc.distance[site.edge], arc.distance[site.edge + 1], site.t);
            const float width = std::min({35.f * mm, station - arc.distance[join], arc.distance.back() - station + 4.f * mm});
            if (width < (mounted ? 4.f : 10.f) * mm)
                continue;
            const auto phase = d.curves[site.row].density_key;
            auto shift = target - site.position + sample.normal * (std::lerp(-.23f, .26f, phase) * mm);
            // Never graft across a lobe. Transport the same-component rail
            // by at most one sampling interval, keeping its throat fixed.
            if (mounted)
                shift = unit(shift)*std::min(2.15f*mm,length(shift));
            seam.assign(path.begin(), path.end());
            unsigned first = unsigned(seam.size()), last = 0;
            bool valid = true;
            for (unsigned j = join + 1; j < path.size(); ++j) {
                const float weight = ease(1.f - std::abs(arc.distance[j] - station) / width);
                if (weight <= 0.f)
                    continue;
                const auto p = path[j].sample.position, moved = p + shift * weight;
                if (crosses_part(a, p, moved) || crosses_cavity(a, p, moved)) {
                    valid = false;
                    break;
                }
                seam[j].sample.position = moved;
                first = std::min(first, j);
                last = j;
            }
            if (!valid || last == 0 || sampling_fault(seam, join, mm).error > 0.f ||
                curve_residual(seam, join, mm) > std::max(1.015f, curve_residual(path, join, mm)))
                continue;
            const unsigned seg_end = std::min(last + 1, unsigned(path.size() - 1));
            const auto filter = d.curves[site.row].source_component == component ? component : invalid_id;
            for (unsigned j = first; j <= seg_end; ++j) {
                const auto from = seam[j - 1].sample.position, to = seam[j].sample.position;
                if (crosses_cavity(a, from, to) || !source_span_supported(a, from, to, 4.2f * mm, filter) ||
                    open_head_edit_blocked(a, to)) {
                    valid = false;
                    break;
                }
            }
            if (!valid)
                continue;
            extras[site.row].path.swap(seam);
            extras[site.row].join = join;
            reseated[site.row] = true;
            index_shaft(site.row, mounted, std::max(join + 1u, first - 1u), seg_end + 1u, true);
            ++stitched[back];
            if (++accepted >= (mounted ? 2u : 12u) - covered || stitched[back] >= max_reseat)
                break;
        }
        if (accepted)
            filled[tile] += accepted;
    }
    points = 0;
    for (std::size_t i = 0; i < count; ++i)
        points += final_path(i).size();
    if (points > INT32_MAX)
        throw SolveError(MTG_LIMIT_EXCEEDED, "Refined groom exceeds Blender's point domain");
    std::vector<DraftPoint> packed;
    packed.reserve(points);
    std::vector<DraftPoint> trimmed;
    ArcStations terminal;
    for (std::size_t i = 0; i < count; ++i) {
        auto &c = d.curves[i];
        const auto &extra = extras[i];
        auto span = extra.path.empty() ? fitted_path(i) : std::span<const DraftPoint>(extra.path);
        c.scalp_gather_end = extra.path.empty() ? fitted_join(i) : extra.join;
        const auto feature = c.feature >= 0 ? f.features[c.feature].kind : FeatureKind::sheet;
        if (head_groom && a.scalp.is_explicit && c.braid_bundle < 0 && c.updo_region < 0 &&
            c.kind != CurveKind::conformal_undercoat && !raised_curve(f, c) &&
            feature != FeatureKind::decorative_curl && feature != FeatureKind::drill) {
            terminal.set(span);
            const auto end = frontal_return_end(a, c, span, terminal);
            if (end >= 3 && end + 1 < span.size() &&
                trim_free_tip(span, terminal, c.scalp_gather_end, terminal.distance[end], mm, trimmed, true))
                span = trimmed;
        }
        if (head_groom && !a.explicit_head && !a.scalp.is_explicit) {
            const auto end = inferred_free_end(a, c, span);
            if (end + 1 < span.size()) {
                terminal.set(span);
                if (trim_free_tip(span, terminal, c.scalp_gather_end, terminal.distance[end], mm, trimmed, true))
                    span = trimmed;
            }
        }
        c.points = {std::uint32_t(packed.size()), std::uint32_t(span.size())};
        packed.insert(packed.end(), span.begin(), span.end());
    }
    d.points.swap(packed);
}

void RootedRefinement::clear_and_compact(bool head_groom) {
    if (head_groom && !a.explicit_head && !a.scalp.is_explicit && a.strips.empty()) {
        // These guides also serve as the atomic fallback for a small solve.
        // Never compact a render family because its original driver failed.
        parallel_ranges(d.guide_curve_count, o.thread_count, 64, [&](auto first, auto last) {
            InferredStem stem{a};
            std::vector<DraftPoint> trial;
            for (auto i = first; i < last; ++i) {
                const auto &curve = d.curves[i];
                auto path = std::span(d.points).subspan(curve.points.first, curve.points.count);
                if (unsigned(curve.pin.triangle) >= a.scalp.mesh.triangles.size())
                    throw SolveError(MTG_INTERNAL_ERROR, "Missing inferred guide pin");
                if (stem.clear(curve, path))
                    continue;
                const auto n = stem.normal(curve.pin.triangle);
                for (float lift : {.25f, .5f, 1.f, 2.f, 4.f, 8.f}) {
                    trial.assign(path.begin(), path.end());
                    float arc = 0;
                    for (unsigned j = 1; j < path.size() && arc < 32.f * mm; ++j) {
                        arc += length(path[j].sample.position - path[j - 1].sample.position);
                        auto &p = trial[j].sample.position;
                        const auto pin = pin_to_scalp(a.scalp, p, 25.f * mm);
                        if (!pin)
                            continue;
                        const auto axis = j == 1 ? n : stem.normal(pin->triangle);
                        const auto foot = j == 1 ? path.front().sample.position : scalp_pin_position(a.scalp, *pin);
                        const auto move = axis * std::max(0.f, lift * mm - dot(p - foot, axis));
                        if (dot(move, move) > 0 && !crosses_part(a, p, p + move) && !crosses_cavity(a, p, p + move))
                            p = p + move;
                    }
                    if (!stem.clear(curve, trial))
                        continue;
                    bool smooth = true;
                    for (unsigned j = 2; j < path.size(); ++j) {
                        const auto v = trial[j - 1].sample.position;
                        smooth &= dot(unit(v - trial[j - 2].sample.position),
                                      unit(trial[j].sample.position - v)) > .709f;
                    }
                    if (smooth) {
                        std::copy(trial.begin(), trial.end(), path.begin());
                        break;
                    }
                }
            }
        });
        return;
    }
    if (a.explicit_head || a.scalp.is_explicit) {
        const auto clearance_start = PostpassClock::now();
        const bool authored_clearance = a.scalp.is_explicit || !a.explicit_head->closed_oriented;
        std::vector<TubeClearance> results(count);
        std::vector<std::uint8_t> pin_diagnostics(a.scalp.is_explicit ? count : 0);
        std::vector<unsigned> keeps(count);
        parallel_ranges(count, o.thread_count, 128, [&](auto first, auto last) {
            std::vector<Vec3f> offsets;
            std::vector<unsigned> votes;
            std::vector<LaunchState> checkpoints;
            for (auto i = first; i < last; ++i) {
                const auto &curve = d.curves[i];
                const auto path = std::span(d.points).subspan(curve.points.first, curve.points.count);
                if (authored_clearance) {
                    const auto result = clear_authored_tube(a, curve, path, offsets, votes, checkpoints, keeps[i]);
                    results[i] = result.result;
                    if (curve.authored_shell_entry && (result.result == TubeClearance::adjusted ||
                                                       result.result == TubeClearance::trimmed)) {
                        bool valid = authored_root_prefix_supported(a, curve.pin, path.first(curve.authored_shell_entry + 1));
                        const auto size = keeps[i] ? keeps[i] : path.size();
                        for (std::size_t j = curve.authored_shell_entry + 1; valid && j < size; ++j) {
                            const auto &from = path[j - 1].sample;
                            const auto &to = path[j].sample;
                            if (j <= curve.scalp_gather_end) {
                                valid = scalp_approach_supported(a, from.position, to.position) &&
                                    !crosses_part(a, from.position, to.position);
                            } else {
                                const auto component = to.support.face >= 0 ? a.faces[to.support.face].component : invalid_id;
                                valid = !crosses_cavity(a, from.position, to.position) &&
                                    source_span_supported(a, from.position, to.position, 4.5f * mm, component);
                            }
                        }
                        if (!valid)
                            results[i] = TubeClearance::no_clear_prefix;
                    }
                    // Refill and sibling recovery can shift the pin, and tube
                    // clearance can move controls or shorten the final gather.
                    if (a.scalp.is_explicit && results[i] != TubeClearance::blocked_pin &&
                        results[i] != TubeClearance::no_clear_prefix) {
                        const auto size = keeps[i] ? keeps[i] : curve.points.count;
                        const auto join = std::min(curve.scalp_gather_end, size - 2);
                        if (!supported_lower_launch(a, path.first(join + 1)))
                            results[i] = TubeClearance::no_clear_prefix;
                    }
                    if (a.scalp.is_explicit)
                        pin_diagnostics[i] = std::uint8_t(result.invalid_pin) | (std::uint8_t(result.head_launch) << 1);
                } else {
                    results[i] = clear_curve_tube(a, o, path, offsets, votes, keeps[i]);
                }
            }
        });
        const auto blocked = [](TubeClearance result) {
            return result == TubeClearance::blocked_pin || result == TubeClearance::no_clear_prefix;
        };
        bool reject = false;
        for (const auto result : results) {
            reject |= blocked(result);
            refine_diagnostics.adjusted += result == TubeClearance::adjusted;
            refine_diagnostics.trimmed += result == TubeClearance::trimmed;
            refine_diagnostics.blocked_roots += result == TubeClearance::blocked_pin;
        }
        if (a.scalp.is_explicit) {
            for (std::size_t i = 0; i < count; ++i) {
                refine_diagnostics.invalid_scalp_pins += (pin_diagnostics[i] & 1) != 0;
                if (blocked(results[i]) || blocked(results[d.curves[i].guide_curve_index]))
                    continue;
                refine_diagnostics.contact_launches += (pin_diagnostics[i] & 2) != 0;
                refine_diagnostics.surviving_scalp_roots += d.curves[i].pin.triangle >= 0;
            }
        }
        if (refine_diagnostics.trimmed || reject) {
            std::vector<CurveId> guide_remap(d.guide_curve_count, invalid_id);
            std::vector<LockId> lock_remap(d.guide_curve_count, invalid_id);
            CurveId guides = 0;
            LockId locks = 0;
            std::size_t points_written = 0, curves_written = 0;
            for (std::size_t i = 0; i < count; ++i) {
                auto curve = d.curves[i];
                if (blocked(results[i]) || (i >= d.guide_curve_count && guide_remap[curve.guide_curve_index] < 0))
                    continue;
                if (i < d.guide_curve_count) {
                    guide_remap[i] = guides++;
                    if (lock_remap[curve.lock_id] < 0)
                        lock_remap[curve.lock_id] = locks++;
                }
                const auto size = keeps[i] ? keeps[i] : curve.points.count;
                const auto first = d.points.begin() + curve.points.first;
                if (points_written != curve.points.first)
                    std::move(first, first + size, d.points.begin() + points_written);
                curve.points = {std::uint32_t(points_written), size};
                curve.scalp_gather_end = std::min(curve.scalp_gather_end, size - 2);
                curve.guide_curve_index = guide_remap[curve.guide_curve_index];
                if (reject)
                    curve.lock_id = lock_remap[curve.lock_id];
                points_written += size;
                d.curves[curves_written++] = curve;
            }
            if (!guides || curves_written == std::size_t(guides))
                throw SolveError(MTG_NO_GROOM, a.scalp.is_explicit ?
                    "Explicit scalp and collision guards leave insufficient supported roots" :
                    "Head barrier leaves no complete pinned groom");
            refine_diagnostics.rejected = std::uint32_t(count - curves_written);
            refine_diagnostics.rejected_render = refine_diagnostics.rejected - (d.guide_curve_count - guides);
            d.guide_curve_count = guides;
            d.curves.resize(curves_written);
            d.points.resize(points_written);
        }
        refine_diagnostics.clearance_ms = refine_elapsed(clearance_start);
    }
}
} // namespace

unsigned precision_detail::inferred_free_end(const SourceAnalysis &a, const DraftCurve &curve,
                                             std::span<const DraftPoint> path) {
    const auto first = curve.scalp_gather_end + 1;
    unsigned end = unsigned(path.size() - 1);
    const float r = a.cranial.skull_radius;
    const auto at = [&](unsigned j) { return (path[j].sample.position - a.cranial.head_center) * (1.f / r); };
    const bool plait = curve.braid_bundle >= 0 || curve.updo_region == MTG_UPDO_PLAIT;
    const bool coil = curve.updo_region == MTG_UPDO_COIL;
    // The open scalp ends at the occiput. Following the underside of a
    // watertight cap from there can put a perfectly smooth arc in the throat.
    // Keep the descending stroke, including the pinned gather, and taper it
    // before it reaches the jaw/neck or starts sweeping across the nape.
    for (unsigned j = first + 1; j <= end; ++j) {
        const auto p = at(j);
        const auto t = unit(p - at(j - 1));
        if (p.z < -.37f && p.z > -2.25f) {
            const float jaw = std::clamp((p.z + 1.35f) / .82f, 0.f, 1.f);
            const float x = (p.x + .07f - .26f * jaw) / (.60f + .20f * jaw);
            const float y = p.y / (.565f + .10f * jaw);
            if (x*x + y*y < 1.f ||
                (!plait && !coil && p.x < -.30f && std::abs(p.y) < .81f && p.z < -.80f &&
                 at(first).z > p.z + .35f && t.z > -.37f && (std::abs(t.y) > .66f || t.x > .64f))) {
                end = j - 1;
                break;
            }
        }
        // End a descending bang at the lip instead of walking around the
        // pointed end onto the other wall, even on a wide, gradual return.
        if (!plait && !coil && p.x > .72f && std::abs(p.y) < .87f && p.z < .42f &&
            at(first).z > p.z + .20f && ((t.z > -.28f && (t.x < -.35f || std::abs(t.y) > .70f)) ||
             (p.z > -.85f && t.z > -.62f && std::abs(t.y) > .72f && std::abs(p.y) < .57f))) {
            end = j - 1;
            break;
        }
    }
    // Accumulate the bend over a physical distance. A per-joint angle bound
    // misses a tight U made of many individually smooth edges. Large curls
    // and the repeated turns in a braid have a different radius or pitch.
    float arc = 0.f;
    for (unsigned j = 1; j <= end; ++j)
        arc += length(at(j) - at(j - 1));
    const float window = a.frame.canonical_mm(33) / r;
    float suffix = 0.f;
    unsigned j = end;
    while (j > first + 1 && suffix < .25f * arc) {
        const auto out = unit(at(j) - at(j - 1));
        // The tangent at either end of a clamped cubic is already exact.
        // Count the gap *between* the two edges. Charging an entire end
        // handle here missed returns with a long straight exit.
        float walked = 0.f;
        const auto previous_end = end;
        for (unsigned k = j - 1; k > first && walked < window; --k) {
            const auto step = at(k) - at(k - 1);
            const auto in = unit(step);
            const float arc_between = walked + length(step) + length(at(j) - at(j - 1));
            if (dot(in, out) < -.40f && length(at(j) - at(k - 1)) < .88f * arc_between) {
                unsigned peak = k;
                while (peak + 1 < j && dot(at(peak + 1) - at(peak), in) > 0.f)
                    ++peak;
                end = peak;
                break;
            }
            walked += length(step);
        }
        if (end < previous_end) {
            // Retest the shortened suffix: a second fold can be exposed by
            // removing the first. Each step strictly reduces the prefix.
            for (unsigned k = previous_end; k > end; --k)
                arc -= length(at(k) - at(k - 1));
            suffix = 0.f;
            j = end;
        } else {
            suffix += length(at(j) - at(j - 1));
            --j;
        }
    }
    return end;
}

double refine_rooted_curves(const SourceAnalysis &a, const FlowAndFeatures &f, const GeodesicField &g,
                           const SolveOptions &o, GroomDraft &d, bool head_groom) {
    refine_diagnostics = {};
    RootedRefinement work{a, f, g, o, d};
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    if (work.count >= 4096u && a.strips.empty()) {
        if (!d.gpu_accel && d.gpu_attempt.backend.empty())
            d.gpu_accel = GpuSurfaceAccel::create(a, d.gpu_attempt);
        work.gpu = d.gpu_accel;
    }
    refine_diagnostics.gpu = d.gpu_accel ? d.gpu_accel->stats() : d.gpu_attempt;
    if (refine_diagnostics.gpu.backend.empty()) {
        refine_diagnostics.gpu.backend = "none";
        refine_diagnostics.gpu.fallback_reason = a.strips.empty() ? "below_gpu_threshold" : "authored_strips";
    }
#endif
    if (!a.strips.empty()) {
        // These lanes are already sampled and pinned in their own chart.
        // Volume combing/refill would transfer them across UV seams and masks.
        work.clear_and_compact(head_groom);
        return 0.;
    }
    work.fit_and_comb();
    auto stage = PostpassClock::now();
    work.recover_siblings();
    refine_diagnostics.siblings_ms = refine_elapsed(stage);
    stage = PostpassClock::now();
    work.refine_silhouettes();
    refine_diagnostics.silhouettes_ms = refine_elapsed(stage);
    stage = PostpassClock::now();
    work.resolve_sampling();
    refine_diagnostics.sampling_ms = refine_elapsed(stage);
    stage = PostpassClock::now();
    const auto t_align = PostpassClock::now();
    work.align_families();
    const double align_ms = refine_elapsed(t_align);
    const auto t_reseat = PostpassClock::now();
    work.reseat_and_pack(head_groom);
    const double reseat_only_ms = refine_elapsed(t_reseat);
    const auto t_settle = PostpassClock::now();
    geodesic_detail::settle_launches(a, f, d, o.thread_count);
    const double settle_ms = refine_elapsed(t_settle);
    const auto t_win = PostpassClock::now();
    finish_launch_windows(a, f, o, d);
    const double win_ms = refine_elapsed(t_win);
    refine_diagnostics.reseat_pack_ms = refine_elapsed(stage);
    if (const char *v = std::getenv("MTG_GPU_VERBOSE"); v && v[0] == '1') {
        std::fprintf(stderr, "[MTG-GPU] reseat_pack breakdown: align=%.1fms reseat=%.1fms settle=%.1fms launch_win=%.1fms\n",
                     align_ms, reseat_only_ms, settle_ms, win_ms);
        std::fflush(stderr);
    }
    work.clear_and_compact(head_groom);
#if defined(_WIN32) && !defined(__EMSCRIPTEN__)
    if (d.gpu_accel)
        refine_diagnostics.gpu = d.gpu_accel->stats();
#endif
    return work.crown_ms;
}
} // namespace mtg
