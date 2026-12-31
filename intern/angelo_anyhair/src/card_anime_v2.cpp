#if !defined(__EMSCRIPTEN__) || defined(MTG_BUILD_CARDS_V2)
#include "card_v2_internal.hpp"

#include <algorithm>
#include <cmath>
#include <numbers>
#include <map>
#include <string_view>
#include <unordered_map>

namespace mtg {
namespace {
using namespace structural_math;
using U32 = std::uint32_t;

constexpr float tau = 2.f * std::numbers::pi_v<float>;
constexpr U32 all_tile_roles = AH_CARD_V2_TILE_BASE | AH_CARD_V2_TILE_BODY |
                                AH_CARD_V2_TILE_BREAKUP | AH_CARD_V2_TILE_LINING;

U32 hash32(U32 x) {
    x = (x ^ (x >> 16)) * 0x7feb352du;
    x = (x ^ (x >> 15)) * 0x846ca68bu;
    return x ^ (x >> 16);
}

float noise(U32 x) { return float(hash32(x) >> 8) * 0x1p-24f; }
float saturate(float x) { return std::clamp(x, 0.f, 1.f); }
float smooth_step(float x) {
    x = saturate(x);
    return x * x * (3.f - 2.f * x);
}
std::uint8_t byte(float x) { return std::uint8_t(saturate(x) * 255.f + .5f); }
std::uint8_t srgb_byte(float x) {
    x = saturate(x);
    return byte(x < .0031308f ? 12.92f * x : 1.055f * std::pow(x, 1.f / 2.4f) - .055f);
}

struct TilePixels {
    U32 x0, y0, x1, y1;
    U32 gutter_x, gutter_y;
};

TilePixels anime_tile_pixels(const CardV2Options &o, U32 tile) {
    if (!o.tile_count || tile >= o.tile_count || !o.atlas_width || !o.atlas_height)
        throw SolveError(MTG_INTERNAL_ERROR, "Invalid anime atlas tile domain");
    const U32 x0 = tile * o.atlas_width / o.tile_count;
    const U32 x1 = (tile + 1u) * o.atlas_width / o.tile_count;
    const U32 gutter_x = std::clamp(o.atlas_width / 256u, 2u, 8u);
    const U32 gutter_y = std::clamp(o.atlas_height / 256u, 2u, 8u);
    if (x1 <= x0 + 2u * gutter_x + 1u || o.atlas_height <= 2u * gutter_y + 1u)
        throw SolveError(MTG_INTERNAL_ERROR, "Anime atlas tile has no writable interior");
    return {x0, 0, x1, o.atlas_height, gutter_x, gutter_y};
}

void write_pixel(CardV2Storage &storage, std::size_t offset, U32 plane,
                 std::array<std::uint8_t, 4> value) {
    auto &pixels = storage.pixels[plane];
    if (!pixels.empty())
        std::copy(value.begin(), value.end(), pixels.data() + offset);
}

void dilate_alpha_tile(const CardV2Options &o, CardV2Storage &storage, const TilePixels &tile,
                       std::vector<std::uint8_t> &occupied) {
    const int width = int(tile.x1 - tile.x0);
    const int height = int(tile.y1 - tile.y0);
    const auto offset = [&](int x, int y) {
        return std::size_t((int(tile.y0) + y) * int(o.atlas_width) + int(tile.x0) + x) * 4u;
    };
    const auto copy_rgb = [&](std::size_t source, std::size_t destination) {
        if (!storage.pixels[0].empty())
            std::copy_n(storage.pixels[0].data() + source, 3, storage.pixels[0].data() + destination);
        if (!storage.pixels[1].empty())
            std::copy_n(storage.pixels[1].data() + source, 4, storage.pixels[1].data() + destination);
        if (!storage.pixels[2].empty())
            std::copy_n(storage.pixels[2].data() + source, 3, storage.pixels[2].data() + destination);
    };
    const auto try_copy = [&](int destination, int source) {
        if (destination < 0 || destination >= width * height || occupied[std::size_t(destination)] ||
            source < 0 || source >= width * height || occupied[std::size_t(source)] != 1)
            return false;
        occupied[std::size_t(destination)] = 2;
        copy_rgb(offset(source % width, source / width), offset(destination % width, destination / width));
        return true;
    };
    const int steps = std::max(int(tile.gutter_x), int(tile.gutter_y)) + 2;
    for (int pass = 0; pass < steps; ++pass) {
        bool changed = false;
        for (int y = 0; y < height; ++y) {
            for (int x = 0; x < width; ++x) {
                const int destination = y * width + x;
                if (occupied[std::size_t(destination)] != 0)
                    continue;
                const int neighbors[4] = {x > 0 ? destination - 1 : -1,
                                          x + 1 < width ? destination + 1 : -1,
                                          y > 0 ? destination - width : -1,
                                          y + 1 < height ? destination + width : -1};
                for (int source : neighbors) {
                    if (source >= 0 && occupied[std::size_t(source)] == 1) {
                        if (try_copy(destination, source)) {
                            changed = true;
                            break;
                        }
                    }
                }
            }
        }
        for (auto &value : occupied)
            if (value == 2)
                value = 1;
        if (!changed)
            break;
    }
}

void paint_anime_tile(const CardV2Options &o, CardV2Storage &storage, U32 tile_index) {
    const auto tile = anime_tile_pixels(o, tile_index);
    const U32 ix = tile.x0 + tile.gutter_x;
    const U32 ax = tile.x1 - tile.gutter_x - 1u;
    const U32 iy = tile.y0 + tile.gutter_y;
    const U32 ay = tile.y1 - tile.gutter_y - 1u;
    const U32 interior_width = std::max(1u, ax - ix);
    const U32 interior_height = std::max(1u, ay - iy);
    const U32 seed = hash32(o.seed ^ (tile_index * 0x9e3779b9u));
    const bool opaque = o.material == AH_CARD_MATERIAL_OPAQUE_GRADIENT;
    const U32 density = storage.tiles[tile_index].density_class;
    const U32 fibers = 14u + 5u * (density == AH_CARD_V2_DENSITY_DENSE ? 2u : density == AH_CARD_V2_DENSITY_MEDIUM ? 1u : 0u);
    std::vector<std::uint8_t> occupied(std::size_t(tile.x1 - tile.x0) * (tile.y1 - tile.y0));

    const float phase = tau * noise(seed ^ 0x2d7a91u);
    for (U32 y = tile.y0; y < tile.y1; ++y) {
        const float v = saturate(float(std::clamp(y, iy, ay) - iy) / float(interior_height));
        const float root = smooth_step(v / .16f);
        const float tip = smooth_step((v - .78f) / .22f);
        const float shaded = std::lerp(.76f, .90f, root) - .08f * tip;
        for (U32 x = tile.x0; x < tile.x1; ++x) {
            const bool interior = x >= ix && x <= ax && y >= iy && y <= ay;
            if (!opaque && !interior)
                continue;
            const float u = saturate(float(std::clamp(x, ix, ax) - ix) / float(interior_width));
            const float brush = .030f * std::sin(tau * (10.f * u + .09f * v) + phase) +
                                .016f * std::sin(tau * (23.f * u - .16f * v) - phase * .37f);
            const float strand_position = u * float(fibers) + .11f * std::sin(tau * (.72f * v) + phase);
            const auto strand_id = std::int32_t(std::floor(strand_position));
            const float across = 2.f * (strand_position - float(strand_id)) - 1.f;
            const float strand_jitter = noise(seed ^ U32(strand_id + 17));
            const float strand_width = .63f - .08f * v + .06f * strand_jitter;
            const float strand_alpha = saturate((strand_width - std::abs(across)) * 6.f) *
                                       smooth_step((.92f - v) * 8.f);
            const float derivative = .11f * tau * .72f * std::cos(tau * (.72f * v) + phase);
            const float ridge = std::sin(tau * strand_position);
            const auto normal = unit(Vec3f{.13f * ridge + .035f * std::sin(tau * (7.f * u) + phase),
                                           -.13f * ridge * derivative / float(fibers), 1.f});
            const float band_center = .344f + .014f * std::sin(tau * (2.f * u) + phase);
            const float band_v = (v - band_center) / .063f;
            const float highlight = std::exp(-.5f * band_v * band_v);
            const float sheen = .096f * highlight * (.95f + .05f * std::cos(tau * strand_position));
            const float tone_linear = opaque ? shaded + sheen + (1.f - .77f * highlight) * brush
                                             : shaded + sheen + brush - .032f * std::abs(across);
            const auto tone = srgb_byte(tone_linear);
            const float warmth = opaque ? (.008f * (1.f - root) + .010f * tip) : 0.f;
            const auto coverage = opaque ? std::uint8_t(255) : byte(strand_alpha);
            const auto offset = std::size_t(y) * o.atlas_width * 4u + std::size_t(x) * 4u;
            write_pixel(storage, offset, 0, {srgb_byte(tone_linear + warmth), tone,
                                            srgb_byte(tone_linear - warmth), coverage});
            write_pixel(storage, offset, 1,
                        {byte(.5f + .5f * normal.x), byte(.5f + .5f * normal.y),
                         byte(.5f + .5f * normal.z), byte(std::atan2(1.f, derivative / float(fibers)) / tau)});
            write_pixel(storage, offset, 2,
                        {byte(float(std::max(0, strand_id)) / float(fibers)), byte(v),
                         byte(.22f + .58f * highlight + .06f * (1.f + std::cos(tau * strand_position))), coverage});
            if (interior && (opaque || coverage != 0))
                occupied[std::size_t(y - tile.y0) * (tile.x1 - tile.x0) + (x - tile.x0)] = 1;
        }
    }
    if (!opaque)
        dilate_alpha_tile(o, storage, tile, occupied);
}

// Anime fits ordered scan sections. Each lock owns its surface and tip.
void write_vec(float (&out)[3], Vec3f v) { out[0] = v.x; out[1] = v.y; out[2] = v.z; }
struct CheekCut {
    Vec3f center{};
    std::vector<Vec3f> edge;
    float perimeter{};
    FaceId face{invalid_id};
};

// Join cut segments across the welded source edges, including UV seams.
std::vector<CheekCut> cheek_cuts(const SourceAnalysis &source, float z, float side) {
    const auto &head = source.cranial;
    const float r = head.skull_radius;
    std::vector<CheekCut> segments;
    std::vector<U32> parent;
    std::unordered_map<std::uint64_t, U32> owners;
    const auto root = [&](U32 i) {
        while (parent[i] != i) {
            parent[i] = parent[parent[i]];
            i = parent[i];
        }
        return i;
    };
    for (U32 fi = 0; fi < source.mesh.triangles.size(); ++fi) {
        const auto classification = source.faces[fi].classification;
        if (classification != FaceClass::exterior && classification != FaceClass::cavity)
            continue;
        const auto &tri = source.mesh.triangles[fi];
        std::array<Vec3f, 2> points{};
        std::array<std::uint64_t, 2> keys{};
        U32 n = 0;
        for (U32 i = 0; i < 3; ++i) {
            const auto a = source.mesh.vertices[tri[i]], b = source.mesh.vertices[tri[(i + 1) % 3]];
            if ((a.z <= z) == (b.z <= z))
                continue;
            points[n] = a + (b - a) * ((z - a.z) / (b.z - a.z));
            const U32 u = source.topology.welded_vertex[tri[i]], v = source.topology.welded_vertex[tri[(i + 1) % 3]];
            keys[n++] = (std::uint64_t(std::min(u, v)) << 32) | std::max(u, v);
        }
        if (n != 2)
            continue;
        const auto center = (points[0] + points[1]) * .5f;
        const auto d = (center - head.head_center) * (1.f / r);
        const float weight = length(points[1] - points[0]);
        if (d.x < -.12f || d.x > 1.51f || side * d.y < .07f || side * d.y > 1.51f || weight <= 1e-7f * r)
            continue;
        const U32 i = U32(parent.size());
        parent.push_back(i);
        for (auto key : keys) {
            const auto [owner, fresh] = owners.try_emplace(key, i);
            if (!fresh)
                parent[root(i)] = root(owner->second);
        }
        segments.push_back({center * weight, {points[0], points[1]}, weight, FaceId(fi)});
    }
    std::vector<CheekCut> cuts(segments.size());
    for (U32 i = 0; i < segments.size(); ++i) {
        const auto &segment = segments[i];
        auto &cut = cuts[root(i)];
        cut.center = cut.center + segment.center;
        cut.perimeter += segment.perimeter;
        cut.face = segment.face;
        cut.edge.insert(cut.edge.end(), segment.edge.begin(), segment.edge.end());
    }
    for (auto &cut : cuts)
        if (cut.perimeter > 0.f)
            cut.center = cut.center * (1.f / cut.perimeter);
    std::erase_if(cuts, [&](const CheekCut &cut) {
        if (cut.edge.size() < 6 || cut.perimeter < .026f * r || cut.perimeter > 1.25f * r)
            return true;
        const auto d = (cut.center - head.head_center) * (1.f / r);
        return d.x < .14f || d.x > 1.24f || side * d.y < .34f || side * d.y > 1.25f ||
               std::ranges::any_of(cut.edge, [&](Vec3f p) { return length(p - cut.center) > .23f * r; });
    });
    return cuts;
}

} // namespace

std::optional<CardFlowRail> trace_card_cheek(const CardV2Context &ctx, float side) {
    const auto &source = ctx.analysis.source;
    const auto &head = source.cranial;
    if (source.explicit_head)
        return {};
    const float r = head.skull_radius;
    struct Track { std::vector<CheekCut> cuts; U32 level; };
    std::vector<Track> tracks;
    for (U32 level = 0; level < 61; ++level) {
        const float z = head.head_center.z - r * (.26f + .025f * float(level));
        for (auto &cut : cheek_cuts(source, z, side)) {
            Track *best = nullptr;
            float distance = .103f * r;
            for (auto &track : tracks) {
                if (track.level == level || level - track.level > 2)
                    continue;
                const auto d = length(cut.center - track.cuts.back().center);
                if (d < distance) {
                    best = &track;
                    distance = d;
                }
            }
            if (best) {
                best->cuts.push_back(std::move(cut));
                best->level = level;
            } else {
                tracks.push_back({{std::move(cut)}, level});
            }
        }
    }
    const Track *best = nullptr;
    float score = 0.f;
    for (const auto &track : tracks) {
        const auto &front = track.cuts.front().center;
        const auto &back = track.cuts.back().center;
        const float span = (front.z - back.z) / r;
        const float value = span - .32f * std::abs((front.y - head.head_center.y) / r - side * .64f);
        if (span >= .40f && back.z < head.head_center.z - .88f * r && value > score) {
            best = &track;
            score = value;
        }
    }
    if (!best)
        return {};
    const auto &cuts = best->cuts;
    CardFlowRail result{};
    result.lane.feature = invalid_id;
    const U32 count = std::min(24u, U32(cuts.size()));
    for (U32 i = 0; i < count; ++i) {
        const auto &cut = cuts[i * (cuts.size() - 1) / (count - 1)];
        const auto hit = nearest_exterior_seeded(source, cut.center, .18f * r, {}, cut.face);
        if (!hit)
            continue;
        if (result.lane.feature < 0)
            result.lane.feature = ctx.analysis.flow.feature_by_face[hit->ref.face];
        result.lane.points.push_back({cut.center, {1.f, 0.f, 0.f}, hit->ref});
    }
    if (result.lane.points.size() < 5)
        return {};
    result.lane.component = source.faces[result.lane.points.front().support.face].component;
    if (!route_card_rail(ctx.analysis, result))
        return {};
    return result;
}

// Lateral knife edges share a plane. Only the central ridge catches the
// outer highlight, and a shallow backing closes the blade.
void anime_diamond_row(CardV2Row &row, Vec3f center, Vec3f lateral, Vec3f normal, float width) {
    const auto edge = lateral * (.5f * width);
    row.position = {center - edge, center + normal * (.145f * width),
                    center + edge, center - normal * (.035f * width)};
}

static bool append_loft(const CardV2Context &ctx, std::span<const CardV2Row> rows, AhCardsV2CardRange range,
                        CardV2Geometry &out, bool blunt) {
    constexpr U32 sides = 4;
    if (rows.size() < 3u - U32(blunt))
        return false;
    const U32 rings = U32(rows.size() - !blunt);
    const auto &frame = ctx.analysis.source.frame;
    range.first_vertex = U32(out.vertices.size());
    range.first_index = U32(out.indices.size());
    range.first_quad_index = U32(out.quad_indices.size());
    range.flags |= AH_CARD_V2_RANGE_LOFT_CAPS;
    range.is_closed_tube = 1;
    range.tip_archetype = blunt ? AH_CARD_V2_TIP_BLUNT : AH_CARD_V2_TIP_TAPERED;
    const auto &tile = ctx.tiles[range.tile_index];
    const U32 root = range.first_vertex, apex = root + rings * sides;
    const auto center = [](const CardV2Row &row) { return (row.position[0] + row.position[2]) * .5f; };
    const auto pos = [&](U32 i) { return rows[(i - root) / sides].position[(i - root) % sides]; };
    std::vector<float> arc(rows.size());
    for (U32 i = 1; i < rows.size(); ++i) {
        const auto next = i == rings ? rows[i].position[0] : center(rows[i]);
        arc[i] = arc[i - 1] + length(next - center(rows[i - 1]));
        if (!(arc[i] > arc[i - 1]))
            return false;
    }
    // Check all faces before committing indices or UVs.
    const float epsilon = frame.canonical_mm(.001f);
    const auto valid = [&](U32 a, U32 b, U32 c) {
        return length(cross(pos(b) - pos(a), pos(c) - pos(a))) > epsilon * epsilon;
    };
    if (!valid(root, root + 2, root + 1) || !valid(root, root + 3, root + 2))
        return false;
    for (U32 i = 0; i < rings; ++i) {
        const U32 row = root + i * sides;
        for (U32 k = 0; k < sides; ++k) {
            const U32 next = (k + 1) % sides;
            if (i + 1 == rings) {
                if (blunt)
                    continue;
                if (!valid(row + k, row + next, apex))
                    return false;
            } else if (!valid(row + k, row + next, row + sides + next) ||
                       !valid(row + k, row + sides + next, row + sides + k)) {
                return false;
            }
        }
    }
    const auto push = [&](U32 vertex, float u, float v, auto &indices, auto &uv) {
        indices.push_back(vertex);
        uv.push_back(std::lerp(tile.u0, tile.u1, u));
        uv.push_back(std::lerp(tile.v0, tile.v1, v));
    };
    const auto tri = [&](std::array<U32, 3> ids, std::array<Vec2f, 3> uv) {
        for (unsigned k = 0; k < 3; ++k)
            push(ids[k], uv[k].x, uv[k].y, out.indices, out.index_uv);
    };
    for (U32 i = 0; i + 1 < rings; ++i) {
        const U32 row = root + i * sides;
        const float v0 = arc[i] / arc.back(), v1 = arc[i + 1] / arc.back();
        for (U32 k = 0; k < sides; ++k) {
            const U32 next = (k + 1) % sides;
            const float u0 = float(k) / float(sides), u1 = float(k + 1) / float(sides);
            const std::array<U32, 4> ids{row + k, row + next, row + sides + next, row + sides + k};
            const std::array<Vec2f, 4> uv{{{u0, v0}, {u1, v0}, {u1, v1}, {u0, v1}}};
            for (unsigned c = 0; c < 4; ++c)
                push(ids[c], uv[c].x, uv[c].y, out.quad_indices, out.quad_index_uv);
            tri({ids[0], ids[1], ids[2]}, {uv[0], uv[1], uv[2]});
            tri({ids[0], ids[2], ids[3]}, {uv[0], uv[2], uv[3]});
        }
    }
    if (blunt) {
        auto cap = [&](U32 start, float v, std::array<U32, 3> face) {
            std::array<Vec2f, 3> uv;
            for (int i = 0; i < 3; ++i) {
                float angle = tau * face[i] / 4;
                uv[i] = {.5f + .44f * std::cos(angle), v + .056f * std::sin(angle)};
                face[i] += start;
            }
            tri(face, uv);
        };
        cap(root, .08f, {3, 2, 1});
        cap(root, .08f, {3, 1, 0});
        cap(apex - sides, .92f, {0, 1, 2});
        cap(apex - sides, .92f, {0, 2, 3});
    } else {
        for (U32 k = 1; k + 1 < sides; ++k) {
            // Root cap uses a separate nondegenerate planar UV island within the tile.
            const auto cap_uv = [sides](U32 side) {
                const float angle = float(side) * tau / float(sides);
                return Vec2f{.50f + .44f * std::cos(angle), .08f + .056f * std::sin(angle)};
            };
            tri({root, root + k + 1, root + k}, {cap_uv(0), cap_uv(k + 1), cap_uv(k)});
        }
        for (U32 k = 0; k < sides; ++k) {
            const U32 row = apex - sides;
            const float u0 = float(k) / float(sides), u1 = float(k + 1) / float(sides);
            const float v = arc[rings - 1] / arc.back();
            tri({row + k, row + (k + 1) % sides, apex}, {{{u0, v}, {u1, v}, {.5f * (u0 + u1), 1.f}}});
        }
    }
    const auto end = apex + !blunt;
    std::vector<Vec3f> normals(end - root);
    for (std::size_t i = range.first_index; i < out.indices.size(); i += 3) {
        const U32 a = out.indices[i], b = out.indices[i + 1], c = out.indices[i + 2];
        const auto normal = cross(pos(b) - pos(a), pos(c) - pos(a));
        for (const U32 j : {a, b, c})
            normals[j - root] = normals[j - root] + normal;
    }
    for (U32 i = root; i < end; ++i) {
        const auto &row = rows[(i - root) / sides];
        auto normal = unit(normals[i - root]);
        AhCardsV2Vertex v{};
        write_vec(v.position, frame.world_position(pos(i)));
        write_vec(v.normal, frame.world_direction(normal));
        std::copy(row.color.begin(), row.color.end(), v.linear_rgba);
        v.linear_rgba[3] = 1.f;
        out.vertices.push_back(v);
    }
    range.vertex_count = U32(out.vertices.size()) - range.first_vertex;
    range.index_count = U32(out.indices.size()) - range.first_index;
    range.quad_index_count = U32(out.quad_indices.size()) - range.first_quad_index;
    out.cards.push_back(range);
    return true;
}

bool append_anime_blade_v2(const CardV2Context &ctx, std::span<const CardV2Row> rows, AhCardsV2CardRange range,
                           CardV2Geometry &out) {
    return append_loft(ctx, rows, range, out, false);
}

std::vector<AhCardsV2TileRect> make_anime_tiles_v2(const CardV2Options &o) {
    std::vector<AhCardsV2TileRect> tiles;
    tiles.reserve(o.tile_count);
    for (U32 i = 0; i < o.tile_count; ++i) {
        const auto tile = anime_tile_pixels(o, i);
        const U32 named_role = 1u << (i % 4u);
        const U32 roles = o.tile_count < 4u ? all_tile_roles : named_role;
        const U32 density = named_role == AH_CARD_V2_TILE_BASE || named_role == AH_CARD_V2_TILE_LINING
                                ? AH_CARD_V2_DENSITY_DENSE
                                : named_role == AH_CARD_V2_TILE_BODY ? AH_CARD_V2_DENSITY_MEDIUM
                                                                     : AH_CARD_V2_DENSITY_LIGHT;
        tiles.push_back({(float(tile.x0 + tile.gutter_x) + .5f) / float(o.atlas_width),
                         (float(tile.y0 + tile.gutter_y) + .5f) / float(o.atlas_height),
                         (float(tile.x1 - tile.gutter_x) - .5f) / float(o.atlas_width),
                         (float(tile.y1 - tile.gutter_y) - .5f) / float(o.atlas_height), density, roles});
    }
    return tiles;
}

void bake_anime_atlas_v2(const CardV2Options &o, CardV2Storage &storage) {
    constexpr std::array<U32, 3> semantics{AH_CARD_V2_ALBEDO_ALPHA_SRGB, AH_CARD_V2_NORMAL_FLOW_LINEAR,
                                           AH_CARD_V2_ATTR_ID_DEPTH_LINEAR};
    const std::size_t bytes = std::size_t(o.atlas_width) * o.atlas_height * 4u;
    const bool opaque = o.material == AH_CARD_MATERIAL_OPAQUE_GRADIENT;
    storage.planes.clear();
    for (U32 plane = 0; plane < semantics.size(); ++plane) {
        storage.pixels[plane].clear();
        if (!(o.atlas_plane_mask & (1u << plane)))
            continue;
        auto &pixels = storage.pixels[plane];
        pixels.resize(bytes);
        for (std::size_t i = 0; i < bytes; i += 4u) {
            if (plane == 0)
                pixels[i] = pixels[i + 1u] = pixels[i + 2u] = 128, pixels[i + 3u] = opaque ? 255 : 0;
            else if (plane == 1)
                pixels[i] = pixels[i + 1u] = 128, pixels[i + 2u] = 255, pixels[i + 3u] = 128;
            else
                pixels[i] = pixels[i + 1u] = pixels[i + 2u] = pixels[i + 3u] = 0;
        }
        storage.planes.push_back({semantics[plane], AH_CARD_FORMAT_RGBA8, o.atlas_width, o.atlas_height,
                                  o.atlas_width * 4u, MTG_ROW_V0_FIRST, bytes, pixels.data()});
    }
    if (storage.tiles.size() < o.tile_count)
        throw SolveError(MTG_INTERNAL_ERROR, "Anime atlas tile storage is incomplete");
    for (U32 tile = 0; tile < o.tile_count; ++tile)
        paint_anime_tile(o, storage, tile);
}

#ifdef MTG_BUILD_CARDS_V2
namespace {
// Restrict each color lookup to an outward, compatible exterior sheet.
// Fill unobserved or near-black outliers from neighbors, retaining dark hair.
ComponentId shade_loft(const CardV2Context &ctx, const wlr::FittedRibbon &r, std::vector<CardV2Row> &rows) {
    const auto &s = ctx.analysis.source;
    auto R = s.cranial.skull_radius;
    ComponentId component = invalid_id;
    std::vector<float> values;
    std::vector<float> power(rows.size(), -1);
    for (size_t i = 0; i < r.rings.size(); ++i) {
        auto &ring = r.rings[i];
        auto n = unit((ring[0] + ring[2]) * .5f - ring[3]);
        SurfaceFilter filter{};
        filter.normal = n;
        filter.min_normal_dot = .18f;
        if (!r.support.empty())
            filter.component = s.faces[r.support[i * (r.support.size() - 1) / (r.rings.size() - 1)]].component;
        auto hit = nearest_exterior(s, ring[1], .24f * R, filter);
        if (!hit || crosses_cavity(s, ring[1], hit->position))
            continue;
        if (component == invalid_id)
            component = s.faces[hit->ref.face].component;
        auto rgb = sample_base_color(ctx.mesh, hit->ref, ctx.solve.fallback_color);
        float y = rgb[0] + rgb[1] + rgb[2];
        if (y > 1e-7f && std::isfinite(y)) {
            rows[i].color = rgb;
            values.push_back(y);
            power[i] = y;
        }
    }
    std::ranges::sort(values);
    float threshold = values.empty() ? 0.f : .06f * values[values.size() / 2];
    for (int i = 0; i < int(rows.size()); ++i)
        if (power[i] < threshold) {
            rows[i].color = ctx.solve.fallback_color;
            int best = int(rows.size());
            for (int j = 0; j < int(rows.size()); ++j)
                if (power[j] >= threshold && std::abs(i - j) < best) {
                    rows[i].color = rows[j].color;
                    best = std::abs(i - j);
                }
        }
    return component;
}
void bind_loft(const CardV2Context &ctx, const wlr::FittedRibbon &r, CardV2Geometry &out, U32 group, U32 kind) {
    auto &s = ctx.analysis.source;
    auto &f = s.frame;
    auto &c = out.cards.back();
    const U32 id = c.structural_lock_id;
    AhCardsMotionGuide g{};
    g.first_point = U32(out.motion_points.size());
    g.structural_lock_id = id;
    g.motion_group_id = group;
    g.group_kind = kind;
    g.feature_role = c.feature_role;
    g.component_id = c.component_id;
    std::vector<Vec3f> centers;
    for (auto &ring : r.rings)
        centers.push_back((ring[0] + ring[2]) * .5f);
    if (r.apex)
        centers.push_back(*r.apex);
    auto pin = pin_to_scalp(s.scalp, centers.front()).value_or(ScalpPin{});
    g.scalp_triangle = pin.triangle;
    g.attachment_component_id = pin.triangle < 0 ? invalid_id : c.component_id;
    write_vec(g.scalp_barycentric, pin.barycentric);
    if (pin.triangle >= 0) {
        auto p = scalp_pin_position(s.scalp, pin);
        if (length(p - centers.front()) > 1e-5f * s.cranial.skull_radius) {
            centers.insert(centers.begin(), p);
            g.emergence_index = 1;
        }
    }
    g.throat_index = kind == AH_CARD_MOTION_LOOSE ? invalid_id : int(g.emergence_index);
    g.point_count = U32(centers.size());
    std::vector<double> arc(centers.size());
    for (U32 i = 1; i < g.point_count; ++i)
        arc[i] = arc[i - 1] + length(centers[i] - centers[i - 1]);
    for (U32 i = 0; i < g.point_count; ++i) {
        const bool last = i + 1 == g.point_count;
        auto j = std::max(i, g.emergence_index) - g.emergence_index;
        auto &ring = r.rings[std::min(size_t(j), r.rings.size() - 1)];
        auto t = unit(centers[last ? i : i + 1] - centers[i > g.emergence_index ? i - 1 : i]);
        auto n = (ring[0] + ring[2]) * .5f - ring[3];
        auto b = cross(t, unit(n));
        if (length(b) < .01f)
            b = cross(t, unit(ring[2] - ring[0]));
        b = unit(b);
        n = unit(cross(b, t));
        AhCardsMotionPoint p{};
        write_vec(p.position, f.world_position(centers[i]));
        write_vec(p.tangent, f.world_direction(t));
        write_vec(p.normal, f.world_direction(n));
        write_vec(p.binormal, f.world_direction(b));
        p.scalp_arc_u = float(arc[i] / arc.back());
        p.braid_section = kind == AH_CARD_MOTION_BRAID ? r.braid_band : invalid_id;
        out.motion_points.push_back(p);
        if (i < g.emergence_index)
            continue;
        bool tip = last && r.apex;
        out.motion_rows.push_back({c.first_vertex + 4 * j, tip ? 1u : 4u, id, id, group, c.layer_role, i - U32(last),
                                   float(last), p.scalp_arc_u, tip ? 0.f : f.world_length(length(ring[2] - ring[0])),
                                   tip ? 0.f : f.world_length(length(ring[1] - ring[3]))});
    }
    out.motion_guides.push_back(g);
}
} // namespace
// Use the regular atlas and face-corner UV streams. The cap shares its
// position vertices across the polar UV seam, including the pole itself.
static void emit_scalp_shell(const CardV2Context &ctx, const wlr::ScalpShell &shell, CardV2Geometry &out) {
    const auto &s = ctx.analysis.source;
    const auto &frame = s.frame;
    AhCardsV2CardRange range{};
    range.first_vertex = U32(out.vertices.size());
    range.first_index = U32(out.indices.size());
    range.first_quad_index = U32(out.quad_indices.size());
    range.vertex_count = U32(shell.points.size());
    range.index_count = U32(3 * shell.faces.size());
    range.component_id = invalid_id;
    range.layer_role = AH_CARD_LAYER_BASE;
    range.feature_role = AH_CARD_V2_FEATURE_SHEET;
    range.tile_index = card_v2_tile_for_lock(ctx, range.layer_role, 0);
    range.flags = AH_CARD_V2_RANGE_LOFT_CAPS;
    const auto &tile = ctx.tiles[range.tile_index];
    const auto sectors = shell.sectors;
    const auto layers = U32((shell.points.size() - 1) / sectors);
    std::vector<Vec3f> normals(shell.points.size());
    for (auto face : shell.faces) {
        const auto n = cross(shell.points[face[1]] - shell.points[face[0]], shell.points[face[2]] - shell.points[face[0]]);
        // Four radial UV charts give the liner the same strand scale as the
        // adjacent lofts. Unwrap the corner at each chart seam and fan the UVs
        // at the shared pole without splitting its geometry or its normal.
        const U32 chart_width = sectors / 4;
        U32 sector = sectors;
        for (auto v : face)
            if (v)
                sector = std::min(sector, (v - 1) % sectors);
        if (sector == 0 && std::ranges::any_of(face, [&](U32 v) { return v && (v - 1) % sectors == sectors - 1; }))
            sector = sectors - 1;
        const U32 start = sector / chart_width * chart_width;
        for (auto v : face) {
            normals[v] = normals[v] + n;
            const float col = v ? float(((v - 1) % sectors + sectors - start) % sectors)
                                : float(sector - start) + .5f;
            const float along = v ? float(1 + (v - 1) / sectors) / layers : 0.f;
            const float u = .10f + .80f * col / chart_width + .055f * along;
            out.indices.push_back(range.first_vertex + v);
            out.index_uv.push_back(std::lerp(tile.u0, tile.u1, u));
            out.index_uv.push_back(std::lerp(tile.v0, tile.v1, along * .72f));
        }
    }
    std::vector<LinearRgb> colors(shell.points.size(), ctx.solve.fallback_color);
    for (U32 i = 0; i < shell.points.size(); ++i) {
        const auto &ref = shell.witnesses[i];
        if (ref.face == invalid_id)
            continue;
        colors[i] = sample_base_color(ctx.mesh, ref, ctx.solve.fallback_color);
        if (range.component_id == invalid_id)
            range.component_id = s.faces[ref.face].component;
    }
    // Blur the source shading across the scalp, including the shared pole.
    for (int pass = 0; pass < 4; ++pass) {
        auto prev = colors;
        for (U32 i = 1; i < colors.size(); ++i) {
            const U32 row = (i - 1) / sectors, col = (i - 1) % sectors, start = 1 + row * sectors;
            for (unsigned rgb = 0; rgb < 3; ++rgb)
                colors[i][rgb] = .5f * prev[i][rgb] + .125f *
                    (prev[start + (col + sectors - 1) % sectors][rgb] + prev[start + (col + 1) % sectors][rgb] +
                     prev[row ? i - sectors : 0][rgb] + prev[row + 1 < layers ? i + sectors : i][rgb]);
        }
        for (unsigned rgb = 0; rgb < 3; ++rgb) {
            float sum = 0.f;
            for (U32 i = 1; i <= sectors; ++i)
                sum += prev[i][rgb];
            colors[0][rgb] = sum / sectors;
        }
    }
    for (U32 i = 0; i < shell.points.size(); ++i) {
        AhCardsV2Vertex v{};
        write_vec(v.position, frame.world_position(shell.points[i]));
        write_vec(v.normal, frame.world_direction(unit(normals[i])));
        std::copy(colors[i].begin(), colors[i].end(), v.linear_rgba);
        v.linear_rgba[3] = 1.f;
        out.vertices.push_back(v);
    }
    out.cards.push_back(range);
    // Bind the entire scalp to the pinned end of its sole guide. No vertex
    // takes weight from the moving end of the guide.
    AhCardsMotionGuide guide{};
    guide.first_point = U32(out.motion_points.size());
    guide.point_count = 2;
    guide.component_id = range.component_id;
    guide.attachment_component_id = guide.scalp_triangle = guide.throat_index = invalid_id;
    guide.feature_role = range.feature_role;
    out.motion_guides.push_back(guide);
    for (unsigned i = 0; i < 2; ++i) {
        AhCardsMotionPoint point{};
        write_vec(point.position, frame.world_position(i ? shell.points[0] : s.cranial.head_center));
        write_vec(point.tangent, frame.world_direction({0, 0, 1}));
        write_vec(point.normal, frame.world_direction({1, 0, 0}));
        write_vec(point.binormal, frame.world_direction({0, 1, 0}));
        point.scalp_arc_u = float(i);
        point.braid_section = invalid_id;
        out.motion_points.push_back(point);
    }
    out.motion_rows.push_back({range.first_vertex, range.vertex_count, 0, 0, 0, AH_CARD_LAYER_BASE, 0, 0, 0, 0, 0});
}

void emit_wlr_cards(const CardV2Context &ctx, const wlr::WlrSolution &sol, CardV2Geometry &out) {
    if (sol.only_base && sol.bed.empty() && sol.scalp.faces.empty())
        throw SolveError(MTG_NO_GROOM, "WLR BASE-only: no interior support passed the concealment test");
    auto &s = ctx.analysis.source;
    auto &f = s.frame;
    auto &head = s.cranial;
    auto &rig = out.motion;
    write_vec(rig.head_center, f.world_position(head.head_center));
    auto radii = f.world_direction(head.head_radii);
    write_vec(rig.head_radii,
              {f.world_length(std::abs(radii.x)), f.world_length(std::abs(radii.y)), f.world_length(radii.z)});
    rig.skull_radius = f.world_length(head.skull_radius);
    if (head.neck) {
        auto &neck = *head.neck;
        auto center = f.world_position({neck.center_xy.x, neck.center_xy.y, neck.z_bottom});
        rig.neck_center_xy[0] = center.x;
        rig.neck_center_xy[1] = center.y;
        rig.neck_z_bottom = center.z;
        rig.neck_z_top = f.world_position({0, 0, neck.z_top}).z;
        auto set = [&](float *dst, Vec2f xy) {
            auto v = f.world_direction({xy.x, xy.y, 0});
            dst[0] = f.world_length(std::abs(v.x));
            dst[1] = f.world_length(std::abs(v.y));
        };
        set(rig.neck_top_radii_xy, neck.top_radii_xy);
        set(rig.neck_bottom_radii_xy, neck.bottom_radii_xy);
    }
    const U32 scalp_groups = !sol.scalp.faces.empty();
    if (scalp_groups)
        emit_scalp_shell(ctx, sol.scalp, out);
    std::map<std::pair<U32, int>, U32> groups;
    auto emit = [&](const wlr::FittedRibbon &r, U32 layer) {
        std::vector<CardV2Row> rows(r.rings.size() + bool(r.apex));
        for (size_t i = 0; i < r.rings.size(); ++i)
            rows[i].position = r.rings[i];
        if (r.apex)
            rows.back().position.fill(*r.apex);
        AhCardsV2CardRange range{};
        auto id = U32(out.cards.size());
        std::string_view role = r.role;
        range.component_id = shade_loft(ctx, r, rows);
        range.structural_lock_id = id;
        range.layer_role = layer;
        range.feature_role = role == "BraidBead"        ? AH_CARD_V2_FEATURE_BRAID
                             : role == "Ahoge"          ? AH_CARD_V2_FEATURE_RAISED
                             : role == "Posterior"      ? AH_CARD_V2_FEATURE_POSTERIOR
                             : role.ends_with("Fringe") ? AH_CARD_V2_FEATURE_BANG
                                                        : AH_CARD_V2_FEATURE_SHEET;
        range.tile_index = card_v2_tile_for_lock(ctx, layer, id);
        if (r.apex && r.rim >= 0)
            range.flags |= AH_CARD_V2_RANGE_SCULPTED_APEX;
        if (!append_loft(ctx, rows, range, out, !r.apex))
            throw SolveError(MTG_INTERNAL_ERROR, "Invalid WLR loft");
        U32 kind = role == "Twintail"    ? AH_CARD_MOTION_TAIL
                   : role == "BraidBead" ? AH_CARD_MOTION_BRAID
                                         : AH_CARD_MOTION_LOOSE;
        int key = kind == AH_CARD_MOTION_LOOSE || r.bundle < 0 ? -1 - int(id) : r.bundle;
        auto group = groups.try_emplace({kind, key}, U32(groups.size())).first->second;
        bind_loft(ctx, r, out, group + scalp_groups, kind);
    };
    for (auto &r : sol.bed)
        emit(r, AH_CARD_LAYER_BASE);
    for (auto &r : sol.ribbons)
        emit(r, AH_CARD_LAYER_BODY);
    rig.group_count = U32(groups.size()) + scalp_groups;
}
#endif

void build_anime_cards_v2(const CardV2Context &ctx, CardV2Geometry &out) {
    build_shingled_cards_v2(ctx, out, true);
}
} // namespace mtg
#endif
