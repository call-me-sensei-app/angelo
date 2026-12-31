#if !defined(__EMSCRIPTEN__) || defined(MTG_BUILD_CARDS_V2)
#include "card_v2_internal.hpp"

#include <algorithm>
#include <numbers>
#include <map>

namespace mtg {
using namespace structural_math;

std::uint32_t card_v2_feature_role(FeatureKind kind) {
    switch (kind) {
    case FeatureKind::sheet: return AH_CARD_V2_FEATURE_SHEET;
    case FeatureKind::bang: return AH_CARD_V2_FEATURE_BANG;
    case FeatureKind::cheek_petal: return AH_CARD_V2_FEATURE_CHEEK;
    case FeatureKind::decorative_curl: return AH_CARD_V2_FEATURE_CURL;
    case FeatureKind::drill: return AH_CARD_V2_FEATURE_DRILL;
    case FeatureKind::braid_lobe: return AH_CARD_V2_FEATURE_BRAID;
    case FeatureKind::thin_wisp: return AH_CARD_V2_FEATURE_WISP;
    case FeatureKind::ahoge: return AH_CARD_V2_FEATURE_RAISED;
    case FeatureKind::posterior: return AH_CARD_V2_FEATURE_POSTERIOR;
    case FeatureKind::updo_coil: return AH_CARD_V2_FEATURE_UPDO;
    }
    throw SolveError(MTG_INTERNAL_ERROR, "Unknown structural feature role");
}

namespace {

constexpr auto all_tile_roles = AH_CARD_V2_TILE_BASE | AH_CARD_V2_TILE_BODY |
                                AH_CARD_V2_TILE_BREAKUP | AH_CARD_V2_TILE_LINING;

struct TilePixels {
    std::uint32_t x0, y0, x1, y1;
    std::uint32_t gutter_x, gutter_y;
};

TilePixels tile_pixels(const CardV2Options &o, std::uint32_t tile) {
    const auto aspect = double(o.atlas_width) / o.atlas_height;
    const auto columns = std::clamp(std::uint32_t(std::ceil(std::sqrt(o.tile_count * aspect))), 1u, o.tile_count);
    const auto rows = (o.tile_count + columns - 1) / columns;
    const auto x = tile % columns, y = tile / columns;
    return {x * o.atlas_width / columns, y * o.atlas_height / rows,
            (x + 1) * o.atlas_width / columns, (y + 1) * o.atlas_height / rows,
            std::clamp(o.atlas_width / 256, 2u, 8u), std::clamp(o.atlas_height / 256, 2u, 8u)};
}

std::uint32_t mix_seed(std::uint32_t x) {
    x = (x ^ (x >> 16)) * 0x7feb352du;
    x = (x ^ (x >> 15)) * 0x846ca68bu;
    return x ^ (x >> 16);
}

float random_unit(std::uint32_t x) {
    return float(mix_seed(x) >> 8) * 0x1p-24f;
}

std::uint8_t byte(float x) {
    return std::uint8_t(std::clamp(x, 0.f, 1.f) * 255.f + .5f);
}

std::uint8_t byte_srgb(float x) {
    return byte(x < .0031308f ? 12.92f * x : 1.055f * std::pow(x, 1.f / 2.4f) - .055f);
}

std::uint32_t tip_role(const StructuralHem *hem) {
    if (!hem)
        return AH_CARD_V2_TIP_UNOBSERVED;
    switch (hem->tip) {
    case StructuralTip::unobserved: return AH_CARD_V2_TIP_UNOBSERVED;
    case StructuralTip::tapered: return AH_CARD_V2_TIP_TAPERED;
    case StructuralTip::blunt: return AH_CARD_V2_TIP_BLUNT;
    case StructuralTip::multi_tip: return AH_CARD_V2_TIP_MULTI;
    }
    throw SolveError(MTG_INTERNAL_ERROR, "Unknown structural tip role");
}

struct GridQuad {
    std::array<std::uint32_t, 4> vertices;
    std::array<Vec2f, 4> uv; // Tile-local. The two emitted triangles share this diagonal.
};
constexpr std::array<unsigned, 6> quad_triangles{0, 1, 2, 0, 2, 3};

} // namespace

[[nodiscard]] std::vector<AhCardsV2TileRect> make_default_card_v2_tiles(const CardV2Options &o) {
    std::vector<AhCardsV2TileRect> tiles;
    tiles.reserve(o.tile_count);
    for (std::uint32_t i = 0; i < o.tile_count; ++i) {
        const auto p = tile_pixels(o, i);
        const auto named_role = 1u << (i % 4);
        const auto roles = i == 0 && o.tile_count < 4 ? all_tile_roles : named_role;
        const std::uint32_t density = named_role == AH_CARD_V2_TILE_BASE || named_role == AH_CARD_V2_TILE_LINING ?
                             AH_CARD_V2_DENSITY_DENSE : named_role == AH_CARD_V2_TILE_BODY ?
                             AH_CARD_V2_DENSITY_MEDIUM : AH_CARD_V2_DENSITY_LIGHT;
        tiles.push_back({(float(p.x0 + p.gutter_x) + .5f) / float(o.atlas_width),
                         (float(p.y0 + p.gutter_y) + .5f) / float(o.atlas_height),
                         (float(p.x1 - p.gutter_x) - .5f) / float(o.atlas_width),
                         (float(p.y1 - p.gutter_y) - .5f) / float(o.atlas_height), density, roles});
    }
    return tiles;
}

std::vector<AhCardsV2TileRect> make_card_v2_tiles(const CardV2Options &o) {
    if (o.style == AH_CARD_STYLE_ANIME_VROID_TUBE)
        return make_anime_tiles_v2(o);
    return make_realistic_tiles_v2(o);
}

std::uint32_t card_v2_tile_for_lock(const CardV2Context &ctx, std::uint32_t layer_role, std::uint32_t lock_id) {
    std::array<std::uint32_t, AH_CARDS_V2_MAX_TILES> choices{};
    std::size_t count = 0;
    for (std::uint32_t i = 0; i < ctx.tiles.size(); ++i)
        if (ctx.tiles[i].role_flags & (1u << layer_role))
            choices[count++] = i;
    if (!count)
        throw SolveError(MTG_INTERNAL_ERROR, "No atlas tile for Cards v2 layer");
    return choices[mix_seed(lock_id ^ ctx.options.seed) % count];
}

AhCardsV2CardRange card_v2_range(const CardV2Context &ctx, const StructuralGuideView &guide,
                               std::uint32_t layer_role, bool closed) {
    if (layer_role > AH_CARD_LAYER_LINING)
        throw SolveError(MTG_INTERNAL_ERROR, "Unknown Cards v2 layer role");
    AhCardsV2CardRange range{};
    range.structural_lock_id = std::uint32_t(guide.structural_lock_id);
    range.component_id = guide.component;
    range.feature_role = card_v2_feature_role(guide.feature);
    range.tip_archetype = tip_role(guide.hem);
    range.layer_role = layer_role;
    range.is_closed_tube = closed ? 1u : 0u;
    range.tile_index = card_v2_tile_for_lock(ctx, layer_role, range.structural_lock_id);
    return range;
}

std::vector<CardV2Sample> sample_card_v2_rail(const CardV2Context &ctx, const StructuralGuideView &guide,
                                             std::size_t row_count, float lateral_limit, std::uint32_t &range_flags) {
    row_count = std::min(row_count, guide.points.size());
    if (row_count < 2)
        throw SolveError(MTG_INTERNAL_ERROR, "Cards v2 rail needs two or more rows");
    const auto &a = ctx.analysis.source;
    const float mm = a.frame.canonical_mm(1);
    std::vector<CardV2Sample> samples;
    samples.reserve(row_count);
    for (std::size_t i = 0; i < row_count; ++i) {
        const auto index = i * (guide.points.size() - 1) / (row_count - 1);
        const auto st = structural_station(ctx.analysis, guide, index);
        CardV2Section section{st.pos, st.outward_normal, st.lateral_axis, 0, 0, {}};
        if (st.raised_cut && st.raised_cut->lateral_observed) {
            const auto &measured = *st.raised_cut;
            const auto &cut = measured.cut;
            const float sign = dot(cut.axis, st.lateral_axis) < 0.f ? -1.f : 1.f;
            section.lateral = cut.axis * sign;
            section.normal = cross(section.lateral, cut.tangent);
            const float center = (cut.left + cut.right) * .5f * sign;
            const float half = std::min((cut.right - cut.left) * .5f, 2.f * lateral_limit);
            section.left = center - half;
            section.right = center + half;
            const auto middle = PlumeSection::slices / 2;
            if (measured.paired_depth_mask & (1u << middle)) {
                const auto depth = cut.depth[middle];
                section.depth = sign > 0.f ? Vec2f{-depth.y, -depth.x} : depth;
            }
            range_flags |= AH_CARD_V2_RANGE_RAISED_SECTION;
        } else {
            const auto proof = probe_structural_section(ctx.analysis, guide, st, lateral_limit, 12.f * mm);
            if (proof.lateral) {
                section.left = proof.lateral->x;
                section.right = proof.lateral->y;
            } else {
                // Milestone 1 uses a deliberately narrow design width when
                // the scan supplies no transverse witness.
                section.left = -.24f * lateral_limit;
                section.right = .24f * lateral_limit;
                range_flags |= AH_CARD_V2_RANGE_WIDTH_UNOBSERVED;
            }
            section.depth = proof.depth;
        }
        if (!section.depth)
            range_flags |= AH_CARD_V2_RANGE_DEPTH_UNOBSERVED;
        samples.push_back({section, sample_base_color(ctx.mesh, st.support, ctx.solve.fallback_color)});
    }
    return samples;
}

void subdivide_ribbon(std::vector<CardV2Row> &rows, std::size_t count) {
    if (rows.size() < 2)
        throw SolveError(MTG_INTERNAL_ERROR, "A cut ribbon needs two distinct sections");
    while (rows.size() < count) {
        float longest = 0.f;
        std::size_t split = 1;
        for (std::size_t j = 1; j < rows.size(); ++j) {
            const float span = length(rows[j].position[1] - rows[j - 1].position[1]);
            if (span > longest) {
                longest = span;
                split = j;
            }
        }
        CardV2Row row;
        for (int k = 0; k < 3; ++k) {
            row.position[k] = (rows[split - 1].position[k] + rows[split].position[k]) * .5f;
            row.color[k] = .5f * (rows[split - 1].color[k] + rows[split].color[k]);
        }
        rows.insert(rows.begin() + split, row);
    }
}

// Check both splits. A valid primary diagonal alone can still hide a bow tie
// from a renderer which chooses the other diagonal. The four corner Jacobians
// must share a hemisphere with the mean transported cross section.
bool ribbon_cell_clear(Vec3f a, Vec3f b, Vec3f c, Vec3f d, float radius) {
    const auto n = cross((b - a) + (c - d), (d - a) + (c - b));
    const auto axis = unit(n);
    const auto forward = [&](Vec3f v) { return dot(v, axis) > std::max(1.e-9f * radius * radius, .12f * length(v)); };
    const auto ab = cross(b - a, c - a), cd = cross(c - a, d - a);
    const auto da = cross(b - a, d - a), bc = cross(c - b, d - b);
    // Keep some margin for world-space float rounding and glTF conversion.
    return forward(ab) && forward(cd) && forward(da) && forward(bc) && dot(unit(ab), unit(cd)) > .30f &&
           dot(unit(da), unit(bc)) > .30f;
}

bool project_ribbon_grid(std::span<CardV2Row> rows, unsigned columns, float radius) {
    const auto n = rows.size();
    // First solve the two hinge inequalities with the analytic derivative
    // of dot(unit(cross(...)), unit(cross(...))). The minimum-norm correction
    // is generally much smaller than changing the frame of an entire row.
    // Area-weighted guards below also catch an antiparallel stationary point.
    const auto hinge = [](Vec3f &a, Vec3f &b, Vec3f &c, Vec3f &d) {
        const auto ab = b - a, ac = c - a, ad = d - a;
        const auto x = cross(ab, ac), y = cross(ac, ad);
        const float ax = length(x), ay = length(y);
        if (!(ax > 0.f && ay > 0.f))
            return;
        const auto m = unit(x), n = unit(y);
        const float cosine = dot(m, n);
        if (cosine > .32f)
            return;
        const auto dx = (n - m * cosine) * (1.f / ax), dy = (m - n * cosine) * (1.f / ay);
        const auto gb = cross(ac, dx), gd = cross(dy, ac);
        const auto gc = cross(dx, ab) + cross(ad, dy);
        const auto ga = (gb + gc + gd) * -1.f;
        const float square = dot(ga, ga) + dot(gb, gb) + dot(gc, gc) + dot(gd, gd);
        if (square <= 0.f)
            return;
        const float amount =
            std::min((.36f - cosine) / square, .16f * std::min(length(ab), length(ad)) / std::sqrt(square));
        a = a + ga * amount;
        b = b + gb * amount;
        c = c + gc * amount;
        d = d + gd * amount;
    };
    for (int step = 0; step < 10; ++step) {
        bool clear = true;
        for (std::size_t i = 1; i < n; ++i) {
            auto &a = rows[i - 1].position, &b = rows[i].position;
            for (unsigned j = 1; j < columns; ++j) {
                auto &p = a[j - 1], &q = a[j], &r = b[j], &s = b[j - 1];
                if (ribbon_cell_clear(p, q, r, s, radius))
                    continue;
                clear = false;
                hinge(p, q, r, s);
                hinge(q, r, s, p);
            }
        }
        if (clear)
            break;
    }

    std::vector<Vec3f> center(n), axis(n), bevel(n);
    std::vector<float> widths(n);
    std::vector<unsigned char> bad(n);
    for (std::size_t i = 0; i < n; ++i) {
        const auto &v = rows[i].position;
        const auto w = v[columns - 1] - v[0];
        widths[i] = length(w);
        axis[i] = unit(w);
        center[i] = v[0] + w * .5f;
        if (columns == 3) {
            bevel[i] = v[1] - center[i];
            center[i] = center[i] + bevel[i] * (1.f / 3.f);
        }
    }
    // Locally project the generators of the ruled surface into a common
    // plane. Do not low-pass the whole strip or move the root and tip.
    for (int pass = 0; pass <= 32; ++pass) {
        std::fill(bad.begin(), bad.end(), 0);
        std::vector<Vec3f> fan(n * columns);
        const auto visit = [&](auto fn) {
            for (std::size_t i = 1; i < n; ++i) {
                const auto &a = rows[i - 1].position, &b = rows[i].position;
                for (unsigned j = 1; j < columns; ++j) {
                    const auto k = (i - 1) * columns + j - 1;
                    const auto x = a[j - 1], y = a[j], z = b[j], w = b[j - 1];
                    fn(i, k, k + 1, k + columns + 1, unit(cross(y - x, z - x)));
                    fn(i, k, k + columns + 1, k + columns, unit(cross(z - x, w - x)));
                }
            }
        };
        visit([&](auto, auto x, auto y, auto z, Vec3f normal) {
            for (auto v : {x, y, z})
                fan[v] = fan[v] + normal;
        });
        visit([&](auto i, auto x, auto y, auto z, Vec3f normal) {
            for (auto v : {x, y, z})
                if (dot(unit(fan[v]), normal) < .18f)
                    bad[i - 1] = bad[i] = 1;
        });
        for (std::size_t i = 1; i < n; ++i) {
            const auto &a = rows[i - 1].position, &b = rows[i].position;
            for (unsigned j = 1; j < columns; ++j)
                if (!ribbon_cell_clear(a[j - 1], a[j], b[j], b[j - 1], radius))
                    bad[i - 1] = bad[i] = 1;
        }
        if (std::ranges::none_of(bad, [](auto bit) { return bit != 0; }))
            return true;
        if (pass == 32)
            return false;
        const auto previous = axis, path = center;
        for (std::size_t i = 0; i < n; ++i) {
            if (!bad[i] && (pass < 3 || (!(i && bad[i - 1]) && !(i + 1 < n && bad[i + 1]))))
                continue;
            const auto l = i ? i - 1 : i, r = std::min(i + 1, n - 1);
            const auto t = unit(unit(path[r] - path[i]) + unit(path[i] - path[l]));
            auto b = previous[i] * 2.f + previous[l] + previous[r];
            b = b - t * (dot(b, t) * .88f);
            if (length(b) > .01f)
                axis[i] = unit(b);
            // Residual twist scales with width divided by row pitch. A tight
            // inside rail needs a smaller radius when rotation alone fails.
            widths[i] *= pass < 2 ? .965f : (pass < 9 ? .92f : .99f);
            const auto normal = unit(cross(axis[i], t));
            bevel[i] = normal * (dot(bevel[i], normal) * (pass < 2 ? .83f : .48f));
            if (pass >= 3 && i && i + 1 < n)
                center[i] = path[i] * .76f + (path[l] + path[r]) * .12f;
            const auto mid = center[i] - bevel[i] * (1.f / 3.f);
            auto &v = rows[i].position;
            v[0] = mid - axis[i] * (.5f * widths[i]);
            v[columns - 1] = mid + axis[i] * (.5f * widths[i]);
            if (columns == 3)
                v[1] = mid + bevel[i];
        }
    }
    return false;
}

// Reverse a connected course as one chart. Keep the original diagonal and
// carry both corner UV streams with their vertices, including mirrored U.
void reverse_ribbon_grid(CardV2Geometry &out, const AhCardsV2CardRange &card) {
    const auto swap_corner = [](auto &index, auto &uv, unsigned a, unsigned b) {
        std::swap(index[a], index[b]);
        for (unsigned k : {0u, 1u})
            std::swap(uv[2 * a + k], uv[2 * b + k]);
    };
    for (unsigned i = 0; i < card.quad_index_count / 4; ++i) {
        const auto q = card.first_quad_index + i * 4, t = card.first_index + i * 6;
        swap_corner(out.quad_indices, out.quad_index_uv, q + 1, q + 3);
        swap_corner(out.indices, out.index_uv, t + 1, t + 5);
        swap_corner(out.indices, out.index_uv, t + 2, t + 4);
    }
}

bool append_card_v2_grid(const CardV2Context &ctx, std::span<const CardV2Row> rows, std::uint32_t columns,
                         AhCardsV2CardRange range, CardV2Geometry &out, CardGridStage stage) {
    const bool complete = stage == CardGridStage::complete;
    const bool closed = range.is_closed_tube != 0;
    if (rows.size() < 2 || (closed ? columns != 4 : columns < 2 || columns > 3) || range.tile_index >= ctx.tiles.size())
        throw SolveError(MTG_INTERNAL_ERROR, "Invalid Cards v2 grid dimensions or tile");
    const auto face_columns = closed ? columns : columns - 1;
    const auto quad_count = (rows.size() - 1) * face_columns + (closed ? 2 : 0);
    if (out.indices.size() / 3 + 2 * quad_count > ctx.options.triangle_budget)
        throw SolveError(MTG_INTERNAL_ERROR, "Cards v2 backend exceeded its triangle budget");

    const auto reject = [&] {
        out.flags |= AH_CARD_V2_OUTPUT_REJECTED_RAILS;
        return false;
    };
    const auto vertex_count = std::uint32_t(rows.size() * columns);
    const auto &frame = ctx.analysis.source.frame;
    std::vector<AhCardsV2Vertex> vertices(vertex_count);
    std::vector<float> arc(rows.size());
    std::vector<GridQuad> quads;
    quads.reserve(quad_count);
    Vec3f previous{};
    for (std::size_t i = 0; i < rows.size(); ++i) {
        Vec3f center{};
        for (std::uint32_t j = 0; j < columns; ++j) {
            const auto p = rows[i].position[j];
            center = center + p * (1.f / float(columns));
            const auto pos = complete ? frame.world_position(p) : Vec3f{};
            auto &v = vertices[i * columns + j];
            v = {{float(pos.x), float(pos.y), float(pos.z)}, {},
                 {rows[i].color[0], rows[i].color[1], rows[i].color[2], 1.f}};
            for (auto x : v.position)
                if (!std::isfinite(x))
                    throw SolveError(MTG_LIMIT_EXCEEDED, "Cards v2 position exceeds float world units");
        }
        if (i)
            arc[i] = arc[i - 1] + length(center - previous);
        previous = center;
    }
    if (!(arc.back() > 0.f && std::isfinite(arc.back())))
        return reject();

    for (std::uint32_t i = 0; i + 1 < rows.size(); ++i) {
        const float v0 = arc[i] / arc.back(), v1 = arc[i + 1] / arc.back();
        if (!(v1 > v0))
            return reject();
        for (std::uint32_t j = 0; j < face_columns; ++j) {
            const float u0 = float(j) / float(face_columns), u1 = float(j + 1) / float(face_columns);
            const auto k = (j + 1) % columns;
            const auto a = i * columns, b = a + columns;
            quads.push_back({{a + j, a + k, b + k, b + j}, {{{u0, v0}, {u1, v0}, {u1, v1}, {u0, v1}}}});
        }
    }
    if (closed) {
        const auto last = vertex_count - columns;
        quads.push_back({{3, 2, 1, 0}, {{{0, .04f}, {.5f, .08f}, {1, .04f}, {.5f, 0}}}});
        quads.push_back({{last, last + 1, last + 2, last + 3}, {{{.5f, 1}, {1, .96f}, {.5f, .92f}, {0, .96f}}}});
    }

    if (complete) {
        std::vector<Vec3f> normals(vertex_count);
        const auto point = [&](std::uint32_t i) { return rows[i / columns].position[i % columns]; };
        const auto world_point = [&](std::uint32_t i) {
            const auto &p = vertices[i].position;
            return Vec3d{p[0], p[1], p[2]};
        };
        for (const auto &quad : quads) {
            for (std::size_t t = 0; t < quad_triangles.size(); t += 3) {
                const auto v0 = quad.vertices[quad_triangles[t]];
                const auto v1 = quad.vertices[quad_triangles[t + 1]];
                const auto v2 = quad.vertices[quad_triangles[t + 2]];
                const auto normal = cross(point(v1) - point(v0), point(v2) - point(v0));
                const auto a = world_point(v0), b = world_point(v1), c = world_point(v2);
                const double nx = (b.y - a.y) * (c.z - a.z) - (b.z - a.z) * (c.y - a.y);
                const double ny = (b.z - a.z) * (c.x - a.x) - (b.x - a.x) * (c.z - a.z);
                const double nz = (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
                const auto expected = frame.world_direction(normal);
                if (!(nx * expected.x + ny * expected.y + nz * expected.z > 0))
                    return reject();
                for (auto vertex : {v0, v1, v2})
                    normals[vertex] = normals[vertex] + normal;
            }
        }
        for (std::uint32_t i = 0; i < vertex_count; ++i) {
            if (!(length(normals[i]) > 1e-18f))
                return reject();
            const auto n = frame.world_direction(unit(normals[i]));
            auto &v = vertices[i];
            v.normal[0] = n.x;
            v.normal[1] = n.y;
            v.normal[2] = n.z;
        }
    }

    range.first_vertex = std::uint32_t(out.vertices.size());
    range.vertex_count = vertex_count;
    range.first_index = std::uint32_t(out.indices.size());
    range.index_count = std::uint32_t(quads.size() * 6);
    range.first_quad_index = std::uint32_t(out.quad_indices.size());
    range.quad_index_count = std::uint32_t(quads.size() * 4);
    out.vertices.insert(out.vertices.end(), vertices.begin(), vertices.end());
    const auto &tile = ctx.tiles[range.tile_index];
    const auto emit = [&](const GridQuad &q, unsigned corner, auto &indices, auto &uv) {
        indices.push_back(range.first_vertex + q.vertices[corner]);
        uv.push_back(std::lerp(tile.u0, tile.u1, q.uv[corner].x));
        uv.push_back(std::lerp(tile.v0, tile.v1, q.uv[corner].y));
    };
    for (const auto &quad : quads) {
        for (unsigned j = 0; j < 4; ++j)
            emit(quad, j, out.quad_indices, out.quad_index_uv);
        for (auto j : quad_triangles)
            emit(quad, j, out.indices, out.index_uv);
    }
    out.cards.push_back(range);
    return true;
}

void validate_card_v2_geometry(const CardV2Context &ctx, const CardV2Geometry &out) {
    const auto broken = [] { throw SolveError(MTG_INTERNAL_ERROR, "Cards v2 backend returned invalid buffer ranges"); };
    if (out.cards.empty())
        throw SolveError(MTG_NO_GROOM, "No suitable structural rails for the selected Cards v2 backend");
    if (out.indices.size() % 3 || out.indices.size() / 3 > ctx.options.triangle_budget ||
        out.index_uv.size() != 2 * out.indices.size() || out.quad_index_uv.size() != 2 * out.quad_indices.size())
        broken();
    const bool anime = ctx.options.style == AH_CARD_STYLE_ANIME_VROID_TUBE;
    const auto lock_count = out.motion_guides.size();
    std::size_t vertex = 0, index = 0, quad = 0, card_id = 0, motion_row = 0;
    for (const auto &card : out.cards) {
        if (card.first_vertex != vertex || card.first_index != index || card.first_quad_index != quad ||
            !card.vertex_count || !card.index_count || card.index_count % 3 || card.quad_index_count % 4 ||
            (!anime && card.quad_index_count && card.quad_index_count / 4 * 6 != card.index_count) ||
            card.tile_index >= ctx.tiles.size() || card.structural_lock_id >= lock_count || card.is_closed_tube > 1)
            broken();
        const bool scalp = anime && card_id == 0 && card.layer_role == AH_CARD_LAYER_BASE &&
                           card.feature_role == AH_CARD_V2_FEATURE_SHEET && !card.is_closed_tube &&
                           !card.quad_index_count && (card.flags & AH_CARD_V2_RANGE_LOFT_CAPS);
        const auto first_motion_row = motion_row;
        auto next_vertex = card.first_vertex;
        for (; motion_row < out.motion_rows.size() && out.motion_rows[motion_row].card_id == card_id; ++motion_row) {
            const auto &binding = out.motion_rows[motion_row];
            if (binding.first_vertex != next_vertex || !binding.vertex_count ||
                binding.guide_id >= out.motion_guides.size())
                broken();
            next_vertex += binding.vertex_count;
        }
        if (motion_row - first_motion_row < (scalp ? 1u : 2u) || next_vertex != card.first_vertex + card.vertex_count)
            broken();
        const auto &root_row = out.motion_rows[first_motion_row];
        const auto &tip_row = out.motion_rows[motion_row - 1];
        const auto &guide = out.motion_guides[root_row.guide_id];
        if (root_row.guide_id != tip_row.guide_id || root_row.segment != guide.emergence_index ||
            root_row.fraction != 0.f || tip_row.segment + 2 != guide.point_count ||
            (scalp ? motion_row != first_motion_row + 1 || root_row.scalp_arc_u != 0.f : tip_row.scalp_arc_u != 1.f))
            broken();
        vertex += card.vertex_count;
        index += card.index_count;
        quad += card.quad_index_count;
        if (vertex > out.vertices.size() || index > out.indices.size() || quad > out.quad_indices.size())
            broken();
        const auto contains = [&](std::uint32_t i) { return i >= card.first_vertex && i < vertex; };
        if (!std::ranges::all_of(std::span(out.indices).subspan(card.first_index, card.index_count), contains) ||
            !std::ranges::all_of(std::span(out.quad_indices).subspan(card.first_quad_index, card.quad_index_count), contains))
            broken();
        if (!anime) {
            // Motion uses the final mesh and a full pin-to-tip arc. Atlas V
            // may intentionally cover a shorter interval on recessed courses.
            if (guide.point_count < 2 || guide.first_point > out.motion_points.size() ||
                guide.point_count > out.motion_points.size() - guide.first_point ||
                guide.emergence_index >= guide.point_count - 1 ||
                guide.structural_lock_id != card.structural_lock_id)
                broken();
            const auto rod = std::span(out.motion_points).subspan(guide.first_point, guide.point_count);
            if (rod.front().scalp_arc_u != 0.f || rod.back().scalp_arc_u != 1.f)
                broken();
            for (std::size_t k = 1; k < rod.size(); ++k)
                if (!(rod[k].scalp_arc_u > rod[k - 1].scalp_arc_u))
                    broken();
            float previous = -1.f;
            for (auto i = first_motion_row; i < motion_row; ++i) {
                const auto &r = out.motion_rows[i];
                if (r.guide_id != root_row.guide_id || r.motion_group_id != guide.motion_group_id ||
                    r.layer_id != card.layer_role || r.vertex_count < 2 || r.vertex_count > 3 ||
                    r.segment < guide.emergence_index || r.segment >= rod.size() - 1 ||
                    !(r.fraction >= 0.f && r.fraction <= 1.f && r.scalp_arc_u > previous) ||
                    !(r.rest_width > 0.f && r.rest_thickness >= 0.f))
                    broken();
                const float u = std::lerp(rod[r.segment].scalp_arc_u, rod[r.segment + 1].scalp_arc_u, r.fraction);
                if (std::abs(r.scalp_arc_u - u) > 1e-6f)
                    broken();
                previous = r.scalp_arc_u;
            }
        }
        if (anime && !scalp) {
            if (!(card.flags & AH_CARD_V2_RANGE_LOFT_CAPS) || !card.is_closed_tube ||
                first_motion_row >= out.motion_rows.size())
                broken();
            const auto sides = root_row.vertex_count;
            const bool capped = card.tip_archetype == AH_CARD_V2_TIP_BLUNT;
            const auto apex_count = capped ? 0u : 1u;
            if (sides != 4 || (card.vertex_count - apex_count) % sides)
                broken();
            const auto rings = (card.vertex_count - apex_count) / sides;
            const auto cap_triangles = capped ? 4u : 6u;
            if (rings < 2 || card.quad_index_count != (rings - 1) * sides * 4 ||
                card.index_count != ((rings - 1) * 2 * sides + cap_triangles) * 3 ||
                motion_row - first_motion_row != rings + apex_count)
                broken();
            const auto apex = card.first_vertex + rings * sides;
            std::size_t qi = card.first_quad_index, ti = card.first_index;
            const auto expect_tri = [&](std::array<std::uint32_t, 3> expected) {
                for (const auto k : expected)
                    if (out.indices[ti++] != k)
                        broken();
            };
            for (std::uint32_t ring = 0; ring + 1 < rings; ++ring) {
                const auto first = card.first_vertex + ring * sides;
                for (std::uint32_t j = 0; j < sides; ++j) {
                    const auto k = (j + 1) % sides;
                    const std::array expected{first + j, first + k, first + sides + k, first + sides + j};
                    for (const auto v : expected)
                        if (out.quad_indices[qi++] != v)
                            broken();
                    expect_tri({expected[0], expected[1], expected[2]});
                    expect_tri({expected[0], expected[2], expected[3]});
                    const auto u = 2 * (qi - 4) + 1;
                    if (!(out.quad_index_uv[u] == out.quad_index_uv[u + 2] &&
                          out.quad_index_uv[u + 4] == out.quad_index_uv[u + 6] &&
                          out.quad_index_uv[u] < out.quad_index_uv[u + 4]))
                        broken();
                }
            }
            const auto root = card.first_vertex;
            if (capped) {
                expect_tri({root + 3, root + 2, root + 1});
                expect_tri({root + 3, root + 1, root});
                const auto tip = apex - sides;
                expect_tri({tip, tip + 1, tip + 2});
                expect_tri({tip, tip + 2, tip + 3});
            } else {
                for (std::uint32_t j = 1; j + 1 < sides; ++j)
                    expect_tri({root, root + j + 1, root + j});
                for (std::uint32_t j = 0; j < sides; ++j)
                    expect_tri({apex - sides + j, apex - sides + (j + 1) % sides, apex});
            }
            for (std::uint32_t i = 0; i < rings + apex_count; ++i) {
                const auto &row = out.motion_rows[first_motion_row + i];
                if (row.guide_id >= out.motion_guides.size() ||
                    out.motion_guides[row.guide_id].structural_lock_id != card.structural_lock_id ||
                    row.card_id != card_id || row.first_vertex != root + i * sides ||
                    row.vertex_count != (i == rings ? 1u : sides))
                    broken();
            }
        }
        ++card_id;
    }
    if (motion_row != out.motion_rows.size() ||
        vertex != out.vertices.size() || index != out.indices.size() || quad != out.quad_indices.size())
        broken();
}

#ifdef MTG_BUILD_CARDS_V2
// Reconstruct endpoint derivatives of the two cubic Hermite half arches.
// The measured shoulder fixes the midpoint value. With normalized half-width,
// H(.5) = (H(0)+H(1))/2 + (H'(0)-H'(1))/8. Use the local surface slope as
// a prior when a shoulder was clipped or falls on a coarse planar facet.
bool sculpted_grid_normals(const SourceAnalysis &s, std::span<const CardV2Row> rows,
                           std::span<const SculptSection> samples, std::vector<Vec3f> &normals, SculptProfile profile) {
    const size_t count = rows.size() * 3;
    std::vector<Vec3f> world(count), fan(count);
    std::vector<std::array<Vec3f, 6>> incident(count);
    std::vector<unsigned> degree(count);
    normals.resize(count);
    for (size_t i = 0; i < count; ++i)
        world[i] = s.frame.world_position(rows[i / 3].position[i % 3]);
    const auto triangle = [&](size_t a, size_t b, size_t c) {
        auto n = cross(world[b] - world[a], world[c] - world[a]);
        if (length(n) <= 1.1e-10f)
            return false;
        n = unit(n);
        for (auto k : {a, b, c}) {
            fan[k] = fan[k] + n;
            incident[k][degree[k]++] = n;
        }
        return true;
    };
    Vec3f lastT{}, lastB{}, lastN{};
    for (size_t i = 0; i < rows.size(); ++i) {
        const size_t k = 3 * i;
        if (i) {
            for (size_t j = k - 3; j < k - 1; ++j) {
                if (!ribbon_cell_clear(world[j], world[j + 1], world[j + 4], world[j + 3],
                                       s.frame.world_length(s.cranial.skull_radius)) ||
                    !triangle(j, j + 1, j + 4) || !triangle(j, j + 4, j + 3))
                    return false;
            }
            Vec3f t = unit((world[k] - world[k - 3]) + (world[k + 1] - world[k - 2]) + (world[k + 2] - world[k - 1]));
            if (i > 1 && dot(t, lastT) < .04f)
                return false;
            lastT = t;
        }
        auto b = unit(world[k + 2] - world[k]);
        if (i && dot(b, lastB) < .05f)
            return false;
        lastB = b;
    }
    for (size_t i = 0; i < rows.size(); ++i) {
        const auto &v = rows[i].position;
        const auto &q = samples[i];
        auto chord = unit(v[2] - v[0]);
        auto along = unit(rows[std::min(i + 1, rows.size() - 1)].position[1] - rows[i ? i - 1 : 0].position[1]);
        auto normal = unit(cross(chord, along));
        auto slope = [&](Vec3f n) { return std::clamp(-dot(n, chord) / std::max(.3f, dot(n, normal)), -1.f, 1.f); };
        float center = std::clamp(slope(q[2].normal), -.24f, .24f) * q[2].confidence;
        Vec3f rowN{};
        for (int rail = 0; rail < 3; ++rail) {
            float derivative = center;
            if (rail != 1) {
                int sign = rail - 1;
                auto &edge = q[2 + 2 * sign];
                auto &shoulder = q[2 + sign];
                auto span = v[rail] - v[1];
                float width = std::max(1.e-9f, std::abs(dot(span, chord)));
                float drop = std::max(0.f, -dot(span, normal) / width);
                float z = dot(edge.position - q[2].position, normal);
                float fraction = z < -.002f ? dot(shoulder.position - q[2].position, normal) / z : .21f;
                fraction = std::lerp(.21f, std::clamp(fraction, .10f, .44f), shoulder.confidence);
                float hermite = 8.f * drop * (.5f - fraction) - sign * center;
                float measured = -sign * slope(edge.normal);
                derivative =
                    -sign * std::clamp(std::lerp(hermite, measured, .26f * edge.confidence), .75f * drop, 1.18f);
                if (profile == SculptProfile::prism)
                    derivative = -sign * std::max(.94f, std::abs(derivative));
            }
            // The posterior lining is a continuous surface. Its nearest
            // exterior witness belongs to a different, convex hair lock.
            // Use the shared bowl tangent, never that lock's edge bevel.
            if (profile == SculptProfile::recess)
                derivative = 0.f;
            Vec3f target = s.frame.world_direction(unit(cross(chord + normal * derivative, along)));
            auto k = 3 * i + rail;
            const auto axis = unit(fan[k]);
            if (dot(axis, target) < .932f) {
                auto lateral = unit(target - axis * dot(axis, target));
                target = unit(axis * .932f + lateral * std::sqrt(1.f - .932f * .932f));
            }
            float weight = 1;
            for (unsigned j = 0; j < degree[k]; ++j) {
                const auto face = incident[k][j];
                float a = dot(axis, face), b = dot(target, face);
                if (a < .05f)
                    return false;
                if (b < .035f)
                    weight = std::min(weight, (a - .035f) / (a - b));
            }
            normals[k] = unit(axis + (target - axis) * weight);
            if (!(dot(normals[k], axis) > .931f))
                return false;
            rowN = rowN + normals[k];
        }
        rowN = unit(rowN);
        if (i && dot(rowN, lastN) < .02f)
            return false;
        lastN = rowN;
    }
    return true;
}

namespace {
// Blade root caps have their own planar UV island. Their six corners
// follow the body triangles and precede the four triangles of the apex fan.
bool ribbon_cap_corner(const AhCardsV2CardRange &card, std::size_t corner) {
    const auto body = card.quad_index_count / 4 * 6;
    const auto cap_corners = card.tip_archetype == AH_CARD_V2_TIP_BLUNT ? 12u : 6u;
    return card.is_closed_tube && corner >= body && corner < body + cap_corners;
}
} // namespace

void map_ribbon_strip_arc(const AhCardsV2TileRect &tile, std::span<const float> arc, std::uint32_t columns,
                          const AhCardsV2CardRange &card, CardV2Geometry &out) {
    const auto map = [&](auto &uv, const auto &indices, std::size_t first, std::size_t count, bool triangles) {
        for (std::size_t k = 0; k < count; ++k) {
            if (triangles && ribbon_cap_corner(card, k))
                continue;
            const auto row = (indices[first + k] - card.first_vertex) / columns;
            uv[2 * (first + k) + 1] = std::lerp(tile.v0, tile.v1, arc[row]);
        }
    };
    map(out.index_uv, out.indices, card.first_index, card.index_count, true);
    map(out.quad_index_uv, out.quad_indices, card.first_quad_index, card.quad_index_count, false);
}

// Convexity alone does not imply an ordered edge when a shoulder narrows.
// Fit the spine by isotonic regression, then intersect the two diagonal
// constraints with a positive longitudinal step on each outer rail.
void order_realistic_chart(std::span<RealisticUVRow> chart, const AhCardsV2TileRect &tile) {
    const auto count = chart.size();
    const float step = .10f * (tile.v1 - tile.v0) / (count - 1);
    struct Block {
        float sum;
        std::size_t size;
        float mean() const { return sum / size; }
    };
    std::vector<Block> blocks;
    for (std::size_t j = 0; j < count; ++j) {
        Block q{chart[j].v[1] - j * step, 1};
        while (!blocks.empty() && blocks.back().mean() > q.mean()) {
            q.sum += blocks.back().sum;
            q.size += blocks.back().size;
            blocks.pop_back();
        }
        blocks.push_back(q);
    }
    std::size_t cursor = 0;
    for (const auto &b : blocks) {
        const float base = std::clamp(b.mean(), tile.v0, tile.v1 - step * (count - 1));
        for (std::size_t j = 0; j < b.size; ++j, ++cursor)
            chart[cursor].v[1] = base + step * cursor;
    }
    for (int k : {0, 2}) {
        const auto width = [&](std::size_t j) {
            const float w = std::abs(chart[j].u[k] - chart[j].u[1]);
            if (!(w > 0.f))
                throw SolveError(MTG_INTERNAL_ERROR, "Collapsed shoulder in a registered ribbon UV chart");
            return w;
        };
        const auto slope = [&](std::size_t j) { return (chart[j].v[k] - chart[j].v[1]) / width(j); };
        const auto limit = [&](std::size_t j) {
            return .93f * (chart[j + 1].v[1] - chart[j].v[1]) / std::max(width(j), width(j + 1));
        };
        // Zero offset from the spine is feasible at every row. First pull
        // positive offsets back toward it, then advance negative offsets.
        for (auto j = count - 1; j > 0; --j) {
            auto &a = chart[j - 1].v;
            const float upper = std::min(chart[j].v[k] - .5f * step, a[1] + (slope(j) + limit(j - 1)) * width(j - 1));
            a[k] = std::min(a[k], std::max(upper, a[1]));
        }
        for (std::size_t j = 1; j < count; ++j) {
            auto &b = chart[j].v;
            const float lower = std::max(chart[j - 1].v[k] + .5f * step, b[1] + (slope(j - 1) - limit(j - 1)) * width(j));
            b[k] = std::max(b[k], lower);
        }
    }
}

void map_realistic_tile(const AhCardsV2TileRect &from, const AhCardsV2TileRect &to, const AhCardsV2CardRange &card,
                        CardV2Geometry &out) {
    const auto map = [&](auto &uv, std::uint32_t first, std::uint32_t count) {
        for (auto j = first; j < first + count; ++j) {
            uv[2*j] = std::lerp(to.u0, to.u1, (uv[2*j] - from.u0) / (from.u1 - from.u0));
            uv[2*j+1] = std::lerp(to.v0, to.v1, (uv[2*j+1] - from.v0) / (from.v1 - from.v0));
        }
    };
    map(out.index_uv, card.first_index, card.index_count);
    map(out.quad_index_uv, card.first_quad_index, card.quad_index_count);
}

// A settled shingle can turn out to carry the only coverage at a seam.
// Change its material without changing its physical layer or its motion ID.
void retile_realistic_strip(const CardV2Context &ctx, CardV2Geometry &out, AhCardsV2CardRange &card, std::uint32_t tile) {
    if (card.is_closed_tube || tile >= ctx.tiles.size() || !(ctx.tiles[tile].role_flags & (1u << card.layer_role)))
        throw SolveError(MTG_INTERNAL_ERROR, "Invalid coverage tile for open ribbon");
    const auto &from = ctx.tiles[card.tile_index], &to = ctx.tiles[tile];
    map_realistic_tile(from, to, card, out);
    card.tile_index = tile;
}

namespace {
using LoftRing = std::array<Vec3f, 4>;
Vec3f loft_center(const LoftRing &r) { return (r[0] + r[2]) * .5f; }
// Four forward rails plus both signed triangles on every side. A fan
// has no transverse edge at its distal end.
bool forward_span(const LoftRing &a, const LoftRing &b, bool fan, float limit) {
    auto chord = loft_center(b) - loft_center(a);
    if (!(dot(chord, chord) > 0))
        return false;
    for (int i = 0; i < 4; ++i) {
        int j = (i + 1) % 4;
        if (!(dot(b[i] - a[i], chord) >= limit * dot(chord, chord)))
            return false;
        auto edge = a[j] - a[i];
        if (!(dot(cross(edge, b[j] - a[i]), cross(edge, chord)) > 0))
            return false;
        if (!fan) {
            edge = b[j] - b[i];
            if (!(dot(cross(b[j] - a[i], b[i] - a[i]), cross(edge, chord)) > 0))
                return false;
        }
        for (auto p : {&a, &b}) {
            if (fan && p == &b)
                continue;
            if (!(dot(cross((*p)[j] - (*p)[i], (*p)[(j + 1) % 4] - (*p)[j]), chord) > 0))
                return false;
        }
    }
    return true;
}
} // namespace

bool protect_loft_turns(std::span<LoftRing> rings, std::optional<Vec3f> apex) {
    if (rings.size() < 2)
        return false;
    if (dot(cross(rings[0][1] - rings[0][0], rings[0][2] - rings[0][0]),
            loft_center(rings[1]) - loft_center(rings[0])) < 0)
        for (auto &r : rings)
            std::swap(r[0], r[2]);
    LoftRing tip{};
    if (apex)
        tip.fill(*apex);
    // Shrink the section, never the fitted centerline. Leave a margin for
    // quantization at the world-space ABI boundary.
    for (int pass = 0; pass <= 6; ++pass) {
        bool good = true;
        for (size_t i = 1; i < rings.size() + bool(apex); ++i) {
            bool fan = i == rings.size();
            if (forward_span(rings[i - 1], fan ? tip : rings[i], fan, .115f))
                continue;
            good = false;
            if (pass == 6)
                return false;
            for (auto j : {i - 1, i})
                if (j < rings.size() && (apex || j + 1 < rings.size())) {
                    auto m = loft_center(rings[j]);
                    for (auto &p : rings[j])
                        p = m + (p - m) * .91f;
                }
        }
        if (good)
            return true;
    }
    return false;
}

void validate_wlr_geometry(const CardV2Context &ctx, const CardV2Geometry &out, const wlr::WlrSolution &sol) {
    auto require = [](bool ok, const char *msg) {
        if (!ok)
            throw SolveError(MTG_INTERNAL_ERROR, msg);
    };
    auto vec = [](const float *x) { return Vec3f{x[0], x[1], x[2]}; };
    auto finite = [](float x) { return std::isfinite(x); };
    const auto R = out.motion.skull_radius;
    const size_t scalp_count = !sol.scalp.faces.empty();
    require(finite(R) && R > 0 && out.motion.group_count && out.cards.size() == out.motion_guides.size() &&
                out.cards.size() == scalp_count + sol.bed.size() + sol.ribbons.size() &&
                out.indices.size() == size_t(sol.triangles) * 3 &&
                out.indices.size() / 3 <= ctx.options.triangle_budget,
            "WLR allocation mismatch");
    require(std::ranges::none_of(sol.ribbons, [](const auto &r) {
                return r.hanging && r.root_state == wlr::Endpoint::Unresolved;
            }), "WLR hanging ribbon without root attachment");
    require(std::ranges::all_of(out.index_uv, finite) && std::ranges::all_of(out.quad_index_uv, finite),
            "Invalid WLR UV");
    for (auto &v : out.vertices)
        require(std::ranges::all_of(v.position, finite) && std::ranges::all_of(v.normal, finite) &&
                    std::ranges::all_of(v.linear_rgba, finite) && length(vec(v.normal)) > .99f,
                "Invalid WLR vertex");
    size_t cursor = 0, points = 0;
    for (size_t id = 0; id < out.cards.size(); ++id) {
        auto &c = out.cards[id];
        auto &g = out.motion_guides[id];
        auto pos = [&](unsigned i) { return vec(out.vertices[i].position); };
        require(c.structural_lock_id == id && g.structural_lock_id == id && g.first_point == points &&
                    g.motion_group_id < out.motion.group_count && points + g.point_count <= out.motion_points.size() &&
                    c.layer_role == (id < scalp_count + sol.bed.size() ? AH_CARD_LAYER_BASE : AH_CARD_LAYER_BODY),
                "WLR guide ownership");
        const bool scalp = id < scalp_count;
        if (scalp) {
            require(!c.is_closed_tube && !c.quad_index_count && c.vertex_count == sol.scalp.points.size() &&
                        c.index_count == sol.scalp.faces.size() * 3 && g.point_count == 2 && cursor < out.motion_rows.size(),
                    "Invalid WLR scalp range");
            const auto &binding = out.motion_rows[cursor++];
            require(binding.first_vertex == c.first_vertex && binding.vertex_count == c.vertex_count &&
                        binding.card_id == id && binding.guide_id == id && binding.segment == 0 && binding.fraction == 0,
                    "Invalid WLR scalp binding");
        }
        float last = -1;
        LoftRing previous{};
        for (unsigned i = 0; i < g.point_count; ++i) {
            auto &p = out.motion_points[points++];
            auto t = vec(p.tangent), n = vec(p.normal), b = vec(p.binormal);
            require(std::ranges::all_of(p.position, finite) && dot(cross(t, n), b) > .999f && p.scalp_arc_u > last &&
                        p.scalp_arc_u <= 1,
                    "WLR guide frame");
            last = p.scalp_arc_u;
            if (scalp || i < g.emergence_index)
                continue;
            require(cursor < out.motion_rows.size(), "Missing WLR motion row");
            auto &row = out.motion_rows[cursor++];
            require(row.guide_id == id && row.motion_group_id == g.motion_group_id && row.layer_id == c.layer_role &&
                        row.fraction == float(i + 1 == g.point_count) && row.segment + unsigned(row.fraction) == i &&
                        row.scalp_arc_u == last && finite(row.rest_width) && finite(row.rest_thickness),
                    "WLR row binding");
            LoftRing ring;
            for (unsigned j = 0; j < 4; ++j)
                ring[j] = pos(row.first_vertex + j % row.vertex_count);
            auto origin = vec(p.position);
            require(length(origin - loft_center(ring)) < 1e-5f * R, "WLR guide off rest row");
            for (auto v : ring) {
                auto d = v - origin;
                require(length(d - (t * dot(t, d) + n * dot(n, d) + b * dot(b, d))) < 1e-5f * R,
                        "WLR rest reconstruction");
            }
            if (i > g.emergence_index)
                require(forward_span(previous, ring, row.vertex_count == 1, .10f), "WLR inverted section or fold");
            previous = ring;
        }
        std::map<std::pair<unsigned, unsigned>, std::pair<int, int>> edges;
        for (unsigned k = 0; k < c.index_count; k += 3) {
            auto f = out.indices.data() + c.first_index + k;
            auto normal = cross(pos(f[1]) - pos(f[0]), pos(f[2]) - pos(f[0]));
            require(length(normal) > 1e-12f * R * R, "WLR degenerate triangle");
            unsigned body = c.quad_index_count / 4 * 6;
            if (!scalp && k >= body && (k < body + 6 || c.tip_archetype == AH_CARD_V2_TIP_BLUNT)) {
                bool root = k < body + 6;
                auto end = root ? g.first_point + g.emergence_index : g.first_point + g.point_count - 1;
                require(dot(normal, vec(out.motion_points[end].position) -
                                        vec(out.motion_points[root ? end + 1 : end - 1].position)) > 0,
                        "WLR inverted cap");
            }
            for (int j = 0; j < 3; ++j) {
                auto a = f[j], b = f[(j + 1) % 3];
                auto &e = edges[std::minmax(a, b)];
                ++e.first;
                e.second += a < b ? 1 : -1;
            }
        }
        unsigned boundary_edges = 0;
        for (const auto &[edge, incidences] : edges) {
            if (scalp && incidences.first == 1) {
                require(edge.first >= c.first_vertex + c.vertex_count - sol.scalp.sectors,
                        "WLR scalp opening above the hairline");
                ++boundary_edges;
            } else {
                require(incidences.first == 2 && !incidences.second, "WLR open or misoriented edge");
            }
        }
        if (scalp)
            require(boundary_edges == sol.scalp.sectors, "WLR scalp boundary mismatch");
    }
    require(points == out.motion_points.size() && cursor == out.motion_rows.size(), "Unowned WLR motion data");
}

void validate_parsed_ribbon_geometry(const CardV2Context &ctx, std::span<const ParsedRibbonLock> locks,
                                     const CardV2Geometry &out) {
    const auto require = [](bool condition, const char *message) {
        if (!condition)
            throw SolveError(MTG_INTERNAL_ERROR, message);
    };
    const auto finite = [](const auto &values) { return std::ranges::all_of(values, [](float v) { return std::isfinite(v); }); };
    const auto vec = [](const float (&v)[3]) { return Vec3f{v[0], v[1], v[2]}; };
    const auto tolerance = 1e-4f;
    const auto valid_frame = [&](const AhCardsMotionPoint &p) {
        const auto t = vec(p.tangent), n = vec(p.normal), b = vec(p.binormal);
        return finite(p.position) && std::abs(length(t) - 1.f) < tolerance &&
               std::abs(length(n) - 1.f) < tolerance && std::abs(length(b) - 1.f) < tolerance &&
               std::abs(dot(t, n)) < tolerance && length(cross(t, n) - b) < tolerance;
    };
    const bool anime = ctx.options.style == AH_CARD_STYLE_ANIME_VROID_TUBE;
    const std::uint32_t columns = anime ? 4u : 3u;
    require(out.motion_guides.size() == locks.size() && out.motion.group_count > 0 &&
            out.motion.group_count <= locks.size(),
            "Parsed ribbon guide or group count does not match accepted tracks");
    require(finite(out.motion.head_center) && finite(out.motion.head_radii) &&
            std::ranges::all_of(out.motion.head_radii, [](float radius) { return radius > 0.f; }) &&
            std::isfinite(out.motion.skull_radius) && out.motion.skull_radius > 0.f,
            "Invalid parsed ribbon collision bounds");
    std::size_t point_count = 0;
    for (std::size_t id = 0; id < locks.size(); ++id) {
        const auto &guide = out.motion_guides[id];
        const auto &lock = locks[id];
        require(guide.first_point == point_count && guide.structural_lock_id == id &&
                guide.motion_group_id < out.motion.group_count &&
                guide.emergence_index <= 1 && guide.point_count == lock.spine_pts.size() + guide.emergence_index &&
                guide.first_point + std::size_t(guide.point_count) <= out.motion_points.size(),
                "Invalid parsed ribbon guide partition");
        const auto points = std::span(out.motion_points).subspan(guide.first_point, guide.point_count);
        require(points.front().scalp_arc_u == 0.f && points.back().scalp_arc_u == 1.f &&
                guide.scalp_triangle == lock.root_pin.triangle && finite(guide.scalp_barycentric),
                "Invalid parsed ribbon attachment or guide endpoints");
        float previous = -1.f;
        for (std::size_t i = 0; i < points.size(); ++i) {
            const auto &p = points[i];
            require(valid_frame(p) && p.scalp_arc_u > previous &&
                    (!i || length(vec(p.position) - vec(points[i - 1].position)) > 0.f),
                    "Non-increasing or non-orthonormal parsed ribbon guide");
            previous = p.scalp_arc_u;
        }
        point_count += guide.point_count;
    }
    require(point_count == out.motion_points.size(), "Unowned parsed ribbon guide points");
    for (const auto &v : out.vertices)
        require(finite(v.position) && finite(v.linear_rgba) && std::abs(length(vec(v.normal)) - 1.f) < tolerance,
                "Non-finite parsed ribbon vertex or invalid normal");

    std::vector<unsigned> layers(locks.size());
    std::size_t row_cursor = 0;
    for (std::size_t card_id = 0; card_id < out.cards.size(); ++card_id) {
        const auto &card = out.cards[card_id];
        const auto id = card.structural_lock_id;
        const auto &guide = out.motion_guides[id];
        const auto points = std::span(out.motion_points).subspan(guide.first_point, guide.point_count);
        require((anime && card.layer_role == AH_CARD_LAYER_BASE) || (!anime && !card.is_closed_tube &&
                (card.layer_role == AH_CARD_LAYER_BASE || card.layer_role == AH_CARD_LAYER_BODY || card.layer_role == AH_CARD_LAYER_LINING)),
                "Invalid parsed ribbon layer or topology");
        const unsigned role = 1u << card.layer_role;
        require((layers[id] & role) == 0 && (ctx.tiles[card.tile_index].role_flags & role),
                "Duplicate parsed ribbon layer or incompatible tile");
        layers[id] |= role;
        const auto first_row = row_cursor;
        while (row_cursor < out.motion_rows.size() && out.motion_rows[row_cursor].card_id == card_id)
            ++row_cursor;
        const auto rows = std::span(out.motion_rows).subspan(first_row, row_cursor - first_row);
        require(anime || (card.vertex_count == columns * rows.size() && card.index_count == 12 * (rows.size() - 1) &&
                          card.quad_index_count == 8 * (rows.size() - 1)), "Invalid parsed ribbon open strip dimensions");
        std::vector<Vec3f> centers;
        centers.reserve(rows.size());
        float previous = -1.f;
        for (std::size_t i = 0; i < rows.size(); ++i) {
            const auto &row = rows[i];
            const bool final = i + 1 == rows.size();
            require(row.vertex_count == (anime && final && card.tip_archetype != AH_CARD_V2_TIP_BLUNT ? 1u : columns) && row.guide_id == id &&
                    row.motion_group_id == guide.motion_group_id && row.layer_id == card.layer_role &&
                    row.segment >= guide.emergence_index && row.segment < guide.point_count - 1 &&
                    row.fraction == float(final) && row.rest_width >= 0.f && std::isfinite(row.rest_width) &&
                    row.rest_thickness >= 0.f && std::isfinite(row.rest_thickness), "Invalid parsed ribbon row address");
            const auto knot = row.segment + std::uint32_t(final);
            require(row.scalp_arc_u == out.motion_points[guide.first_point + knot].scalp_arc_u && row.scalp_arc_u > previous,
                    "Non-increasing parsed ribbon row arc");
            previous = row.scalp_arc_u;
            centers.push_back(vec(points[knot].position));
            const float arc = float(i) / float(rows.size() - 1);
            require(std::abs(row.scalp_arc_u - std::lerp(points[guide.emergence_index].scalp_arc_u, 1.f, arc)) < tolerance,
                    "Uneven parsed ribbon row arc");
        }
        const auto &tile = ctx.tiles[card.tile_index];
        // Closed blades use the full tile. Open strips can skip the root
        // alpha fade but must share a linearly mapped atlas interval per card.
        const float root_v = out.index_uv[2 * card.first_index + 1];
        require(root_v >= tile.v0 && root_v < tile.v1 && (!anime || root_v == tile.v0),
                "Invalid parsed ribbon atlas root");
        const auto atlas_v = [&](std::size_t row) {
            return std::lerp(root_v, tile.v1, float(row) / float(rows.size() - 1));
        };
        for (std::size_t i = 1; i < rows.size(); ++i)
            require(atlas_v(i) > atlas_v(i - 1), "Non-increasing parsed ribbon atlas arc");
        if (!anime) {
            auto quad = std::span(out.quad_indices).subspan(card.first_quad_index, card.quad_index_count);
            auto triangles = std::span(out.indices).subspan(card.first_index, card.index_count);
            for (std::uint32_t i = 0; i + 1 < rows.size(); ++i) {
                for (std::uint32_t j = 0; j + 1 < columns; ++j) {
                    const auto a = card.first_vertex + i * columns + j;
                    const std::array expected{a, a + 1, a + columns + 1, a + columns};
                    require(std::ranges::equal(quad.first(4), expected), "Disconnected parsed ribbon grid");
                    for (std::size_t k = 0; k < quad_triangles.size(); ++k)
                        require(triangles[k] == expected[quad_triangles[k]], "Invalid parsed ribbon grid winding");
                    quad = quad.subspan(4);
                    triangles = triangles.subspan(6);
                }
            }
        }
        const auto validate_uv = [&](const auto &uv, const auto &indices, std::size_t first, std::size_t count, bool triangles) {
            for (std::size_t k = 0; k < count; ++k) {
                const auto row = (indices[first + k] - card.first_vertex) / columns;
                const auto u = uv[2 * (first + k)], v = uv[2 * (first + k) + 1];
                require(u >= tile.u0 && u <= tile.u1 && v >= tile.v0 && v <= tile.v1 &&
                        ((triangles && ribbon_cap_corner(card, k)) ||
                         v == atlas_v(row)), "Invalid parsed ribbon atlas UV");
            }
        };
        validate_uv(out.index_uv, out.indices, card.first_index, card.index_count, true);
        validate_uv(out.quad_index_uv, out.quad_indices, card.first_quad_index, card.quad_index_count, false);
        for (std::size_t k = 0; k < card.index_count; k += 3) {
            const auto tri = std::span(out.indices).subspan(card.first_index + k, 3);
            const auto station = [&](std::uint32_t index) { return (index - card.first_vertex) / columns; };
            const auto position = [&](std::uint32_t index) {
                const auto &p = out.vertices[index].position;
                return Vec3d{p[0], p[1], p[2]};
            };
            const auto a = position(tri[0]), b = position(tri[1]), c = position(tri[2]);
            const Vec3d ab{b.x - a.x, b.y - a.y, b.z - a.z}, ac{c.x - a.x, c.y - a.y, c.z - a.z};
            const Vec3d normal{ab.y * ac.z - ab.z * ac.y, ab.z * ac.x - ab.x * ac.z, ab.x * ac.y - ab.y * ac.x};
            if (ribbon_cap_corner(card, k)) {
                const auto body = card.quad_index_count / 4 * 6;
                const auto n = k < body + 6 ? centers.front() - centers[1] : centers.back() - centers[centers.size() - 2];
                require(normal.x * n.x + normal.y * n.y + normal.z * n.z > 0., "Inverted parsed ribbon cap");
                continue;
            }
            // Use the ring on which this triangle has a transverse edge.
            // The directed ring edge crossed with the forward centerline
            // chord is the outward reference, including the blade's backing.
            const bool edge_at_start = station(tri[0]) == station(tri[1]);
            const auto start = station(tri[0]), end = station(tri[2]);
            const auto chord = centers[end] - centers[start];
            const Vec3d edge = edge_at_start ? ab : Vec3d{b.x - c.x, b.y - c.y, b.z - c.z};
            const Vec3d reference{edge.y * chord.z - edge.z * chord.y, edge.z * chord.x - edge.x * chord.z,
                                  edge.x * chord.y - edge.y * chord.x};
            require(normal.x * reference.x + normal.y * reference.y + normal.z * reference.z > 0.,
                    "Folded or degenerate parsed ribbon face");
        }
    }
    require((layers.front() & AH_CARD_V2_TILE_BASE) && std::ranges::all_of(layers, [&](unsigned mask) {
                return mask == layers.front();
            }), "Incomplete layer coverage across parsed ribbon locks");
}
#endif

void bake_default_card_v2_atlas(const CardV2Options &o, CardV2Storage &storage) {
    const auto count = std::uint64_t(o.atlas_width) * o.atlas_height * 4;
    constexpr std::array<std::uint32_t, 3> semantics{AH_CARD_V2_ALBEDO_ALPHA_SRGB,
        AH_CARD_V2_NORMAL_FLOW_LINEAR, AH_CARD_V2_ATTR_ID_DEPTH_LINEAR};
    const bool opaque = o.material == AH_CARD_MATERIAL_OPAQUE_GRADIENT;
    for (std::uint32_t plane = 0; plane < semantics.size(); ++plane) {
        if (!(o.atlas_plane_mask & (1u << plane)))
            continue;
        auto &pixels = storage.pixels[plane];
        pixels.resize(std::size_t(count));
        for (std::size_t i = 0; i < pixels.size(); i += 4) {
            if (plane == 0) {
                pixels[i] = pixels[i + 1] = pixels[i + 2] = 156;
                pixels[i + 3] = opaque ? 255 : 0;
            } else if (plane == 1) {
                pixels[i] = pixels[i + 1] = 128;
                pixels[i + 2] = 255;
                pixels[i + 3] = 64;
            }
        }
        storage.planes.push_back({semantics[plane], AH_CARD_FORMAT_RGBA8, o.atlas_width, o.atlas_height,
                                  o.atlas_width * 4, MTG_ROW_V0_FIRST, count, pixels.data()});
    }
    const auto put = [&](std::size_t plane, std::size_t offset, std::array<std::uint8_t, 4> rgba) {
        auto &pixels = storage.pixels[plane];
        if (!pixels.empty())
            std::copy(rgba.begin(), rgba.end(), pixels.data() + offset);
    };
    for (std::uint32_t tile = 0; tile < o.tile_count; ++tile) {
        const auto p = tile_pixels(o, tile);
        const auto density = storage.tiles[tile].density_class;
        const auto fibers = 11u + 5u * density;
        const auto seed = mix_seed(o.seed ^ tile);
        const auto ix = p.x0 + p.gutter_x, iy = p.y0 + p.gutter_y;
        const auto ax = p.x1 - p.gutter_x - 1, ay = p.y1 - p.gutter_y - 1;
        for (auto y = p.y0; y < p.y1; ++y) {
            const float v = float(std::clamp(y, iy, ay) - iy) / float(ay - iy);
            const float phase = 6.2831853f * v + 4.f * random_unit(seed);
            const float bend = .22f * std::sin(phase);
            const float derivative = .22f * 6.2831853f * std::cos(phase) / float(fibers);
            const float flow = std::atan2(1.f, derivative) / (2.f * std::numbers::pi_v<float>);
            const float root_fade = std::clamp(v * 12.f, 0.f, 1.f);
            for (auto x = p.x0; x < p.x1; ++x) {
                const float u = float(std::clamp(x, ix, ax) - ix) / float(ax - ix);
                const float strand = u * float(fibers) + bend;
                const auto id = std::int32_t(std::floor(strand));
                const float across = 2.f * (strand - float(id)) - 1.f;
                const auto key = seed ^ std::uint32_t(id);
                const float jitter = random_unit(key);
                const float length = .73f + .27f * random_unit(key ^ 0xa1e48f13u);
                const float w = (.57f + .12f * float(density)) * (1.f - .44f * v);
                const float alpha = std::clamp((w - std::abs(across)) * 7.f, 0.f, 1.f) *
                                    std::clamp((length - v) * 16.f, 0.f, 1.f) * root_fade;
                const bool interior = x >= ix && x <= ax && y >= iy && y <= ay;
                const float highlight = 1.f - across * across;
                const auto tone = byte_srgb((opaque ? .58f + .29f * v : .61f + .13f * v) *
                    (.78f + .14f * jitter + .08f * highlight));
                const auto coverage = opaque ? std::uint8_t(255) : byte(interior ? alpha : 0.f);
                const auto normal = unit(Vec3f{.38f * across, -.13f * derivative * across, 1.f});
                const auto off = std::size_t(4) * (std::size_t(y) * o.atlas_width + x);
                put(0, off, {tone, tone, tone, coverage});
                put(1, off, {byte(.5f + .5f * normal.x), byte(.5f + .5f * normal.y),
                              byte(.5f + .5f * normal.z), byte(flow)});
                put(2, off, {byte(jitter), byte(v), byte(.23f + .5f * highlight + .24f * jitter),
                              interior ? coverage : std::uint8_t(0)});
            }
        }
    }
}

void bake_card_v2_atlas(const CardV2Options &o, CardV2Storage &storage) {
    if (o.style == AH_CARD_STYLE_ANIME_VROID_TUBE)
        bake_anime_atlas_v2(o, storage);
    else
        bake_realistic_atlas_v2(o, storage);
}

} // namespace mtg
#endif
