#include "groom_internal.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <limits>
#include <map>
#include <numbers>
#include <numeric>
#include <tuple>
#include <unordered_map>

namespace mtg {
namespace group1 {
void ranges(std::size_t, std::size_t, unsigned, void *, void (*)(void *, std::size_t, std::size_t));
}
namespace {
template <class F> void parallel(std::size_t n, unsigned threads, F fn, std::size_t grain = 4096) {
    group1::ranges(n, grain, threads, &fn, [](void *ctx, std::size_t a, std::size_t b) {
        for (; a < b; ++a)
            (*static_cast<F *>(ctx))(a);
    });
}
constexpr Vec3f centroid_weights{1.f / 3, 1.f / 3, 1.f / 3};
constexpr float pi = std::numbers::pi_v<float>;
Vec3f operator+(Vec3f a, Vec3f b) {
    return {a.x + b.x, a.y + b.y, a.z + b.z};
}
Vec3f operator-(Vec3f a, Vec3f b) {
    return {a.x - b.x, a.y - b.y, a.z - b.z};
}
Vec3f operator*(Vec3f a, float s) {
    return {a.x * s, a.y * s, a.z * s};
}
float dot(Vec3f a, Vec3f b) {
    return a.x * b.x + a.y * b.y + a.z * b.z;
}
Vec3f cross(Vec3f a, Vec3f b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
float norm(Vec3f a) {
    return std::sqrt(dot(a, a));
}
Vec3f unit(Vec3f a) {
    float d = norm(a);
    return d > 1e-18f ? a * (1 / d) : Vec3f{};
}
Vec3f project(Vec3f a, Vec3f n) {
    return a - n * dot(a, n);
}
float clamp01(float x) {
    return std::clamp(x, 0.f, 1.f);
}
Vec3f center(const CanonicalMesh &m, FaceId f) {
    const auto t = m.triangles[f];
    return (m.vertices[t[0]] + m.vertices[t[1]] + m.vertices[t[2]]) * (1.f / 3);
}
Aabb empty_bounds() {
    constexpr float inf = std::numeric_limits<float>::infinity();
    return {{inf, inf, inf}, {-inf, -inf, -inf}};
}
void expand(Aabb &b, Vec3f p) {
    b.min = {std::min(b.min.x, p.x), std::min(b.min.y, p.y), std::min(b.min.z, p.z)};
    b.max = {std::max(b.max.x, p.x), std::max(b.max.y, p.y), std::max(b.max.z, p.z)};
}

// UVs remain per corner, including across geometric welds. Reduce before
// converting to integer texel indices so large periodic UVs stay in range.
double coordinate(double u, MtgTextureWrap wrap) {
    if (wrap == MTG_WRAP_REPEAT)
        return u - std::floor(u);
    if (wrap == MTG_WRAP_MIRROR) {
        u = std::fmod(std::abs(u), 2.);
        return u > 1 ? 2 - u : u;
    }
    return std::clamp(u, -1., 2.);
}
std::int64_t address(std::int64_t i, std::int64_t size, MtgTextureWrap wrap) {
    if (i >= 0 && i < size)
        return i;
    if (wrap == MTG_WRAP_CLIP)
        return -1;
    if (wrap == MTG_WRAP_CLAMP)
        return std::clamp<std::int64_t>(i, 0, size - 1);
    const auto period = wrap == MTG_WRAP_MIRROR ? 2 * size : size;
    i %= period;
    if (i < 0)
        i += period;
    return i >= size ? period - 1 - i : i;
}
struct PixelCoordinate {
    std::int64_t x, y;
    float u, v;
};
PixelCoordinate pixel_coords(Vec2f uv, unsigned w, unsigned h, MtgTextureWrap wu, MtgTextureWrap wv) {
    double x = coordinate(uv.x, wu) * w - .5, y = coordinate(uv.y, wv) * h - .5;
    double i = std::floor(x), j = std::floor(y);
    return {static_cast<std::int64_t>(i), static_cast<std::int64_t>(j), static_cast<float>(x - i),
            static_cast<float>(y - j)};
}
float decode(float x) {
    return x <= .04045f ? x / 12.92f : std::pow((x + .055f) / 1.055f, 2.4f);
}
float encode(float x) {
    return x <= .0031308f ? 12.92f * x : 1.055f * std::pow(x, 1.f / 2.4f) - .055f;
}
const float *texel_address(const MtgTextureView &t, std::int64_t x, std::int64_t y) {
    x = address(x, t.width, t.wrap_u);
    y = address(y, t.height, t.wrap_v);
    if (x < 0 || y < 0)
        return {};
    if (t.row_order == MTG_ROW_V1_FIRST)
        y = t.height - 1 - y;
    const auto stride = t.row_stride_bytes ? t.row_stride_bytes / sizeof(float) : 4ull * t.width;
    return t.pixels_rgba + static_cast<std::size_t>(y) * stride + 4 * x;
}
Vec3f texel(const MtgTextureView &t, std::int64_t x, std::int64_t y, bool bake) {
    const auto *p = texel_address(t, x, y);
    if (!p)
        return {};
    Vec3f v{p[0], p[1], p[2]};
    if (bake && t.encoding == MTG_RGB_SRGB)
        return {decode(v.x), decode(v.y), decode(v.z)};
    if (!bake && t.encoding == MTG_RGB_NORMAL_GL)
        return v * 2 - Vec3f{1, 1, 1};
    if (!bake && t.encoding == MTG_RGB_LINEAR)
        return {encode(v.x), encode(v.y), encode(v.z)};
    return v;
}
Vec3f lookup(const MtgTextureView &t, Vec2f uv) {
    auto p = pixel_coords(uv, t.width, t.height, t.wrap_u, t.wrap_v);
    return (texel(t, p.x, p.y, true) * (1 - p.u) + texel(t, p.x + 1, p.y, true) * p.u) * (1 - p.v) +
           (texel(t, p.x, p.y + 1, true) * (1 - p.u) + texel(t, p.x + 1, p.y + 1, true) * p.u) * p.v;
}
std::array<Vec2f, 3> face_uv(std::span<const float> uv, FaceId f) {
    auto p = uv.data() + static_cast<std::size_t>(f) * 6;
    return {{{p[0], p[1]}, {p[2], p[3]}, {p[4], p[5]}}};
}
Vec2f interpolate(const std::array<Vec2f, 3> &t, Vec3f w) {
    return {t[0].x * w.x + t[1].x * w.y + t[2].x * w.z, t[0].y * w.x + t[1].y * w.y + t[2].y * w.z};
}
int material_index(const MeshView &mesh, FaceId f) {
    return mesh.triangle_material_slot.empty() ? (mesh.materials.empty() ? -1 : 0)
                                               : mesh.triangle_material_slot[f];
}

// Store symmetric matrices as (Juu, Juv, Jvv). Texel row zero is +V's origin
// after resampling. RGB channel derivatives accumulate independently.
struct TensorMap {
    unsigned w{}, h{};
    MtgTextureWrap wu{}, wv{};
    std::vector<Vec3f> tensor;
};
TensorMap make_tensor(const MtgTextureView &t, unsigned resolution, unsigned threads) {
    float factor =
        std::min(1.f, static_cast<float>(resolution) / static_cast<float>(std::max(t.width, t.height)));
    TensorMap map{std::max(1u, static_cast<unsigned>(std::lround(static_cast<float>(t.width) * factor))),
                  std::max(1u, static_cast<unsigned>(std::lround(static_cast<float>(t.height) * factor))),
                  t.wrap_u,
                  t.wrap_v,
                  {}};
    const unsigned w = map.w, h = map.h;
    const auto n = static_cast<std::size_t>(w) * h;
    std::vector<Vec3f> image(n);
    map.tensor.resize(n);
    parallel(
        h, threads,
        [&](std::size_t y) {
            for (unsigned x = 0; x < w; ++x) {
                const double x0 = static_cast<double>(x) * t.width / w,
                             x1 = static_cast<double>(x + 1) * t.width / w;
                const double y0 = static_cast<double>(y) * t.height / h,
                             y1 = static_cast<double>(y + 1) * t.height / h;
                Vec3f sum{};
                for (auto j = static_cast<std::int64_t>(y0); j < static_cast<std::int64_t>(std::ceil(y1));
                     ++j) {
                    float wy = static_cast<float>(std::min(y1, static_cast<double>(j + 1)) -
                                                  std::max(y0, static_cast<double>(j)));
                    for (auto i = static_cast<std::int64_t>(x0); i < static_cast<std::int64_t>(std::ceil(x1));
                         ++i) {
                        float wx = static_cast<float>(std::min(x1, static_cast<double>(i + 1)) -
                                                      std::max(x0, static_cast<double>(i)));
                        sum = sum + texel(t, i, j, false) * (wx * wy);
                    }
                }
                image[y * w + x] = sum * static_cast<float>(1 / ((x1 - x0) * (y1 - y0)));
            }
        },
        8);
    auto pixel = [&](int x, int y) {
        auto i = address(x, w, t.wrap_u), j = address(y, h, t.wrap_v);
        return i < 0 || j < 0 ? Vec3f{} : image[static_cast<std::size_t>(j) * w + i];
    };
    // Different atlas aspect ratios require derivatives per unit UV, rather than per pixel.
    parallel(
        h, threads,
        [&](std::size_t row) {
            auto y = static_cast<int>(row);
            for (int x = 0; x < static_cast<int>(w); ++x) {
                auto bl = pixel(x - 1, y - 1), br = pixel(x + 1, y - 1), tl = pixel(x - 1, y + 1),
                     tr = pixel(x + 1, y + 1);
                auto dx = (br - bl + tr - tl + (pixel(x + 1, y) - pixel(x - 1, y)) * 2) *
                          (static_cast<float>(w) / resolution);
                auto dy = (tl - bl + tr - br + (pixel(x, y + 1) - pixel(x, y - 1)) * 2) *
                          (static_cast<float>(h) / resolution);
                map.tensor[row * w + x] = {dot(dx, dx), dot(dx, dy), dot(dy, dy)};
            }
        },
        8);
    std::vector<float> energies;
    const std::size_t skip = std::max<std::size_t>(1, n / 131072);
    for (std::size_t i = 0; i < n; i += skip) {
        auto j = map.tensor[i];
        if (j.x + j.z > 1e-8f)
            energies.push_back(j.x + j.z);
    }
    if (energies.empty()) { // Sparse UV islands can fall between percentile samples.
        for (auto j : map.tensor)
            if (j.x + j.z > 1e-8f)
                energies.push_back(j.x + j.z);
        if (energies.empty()) {
            map.tensor.clear();
            return map;
        }
    }
    auto pct = energies.begin() + energies.size() * 9 / 10;
    std::nth_element(energies.begin(), pct, energies.end());
    float inv = 1 / (*pct + 1e-9f);
    auto blur = [&](bool vertical, const std::vector<Vec3f> &src, std::vector<Vec3f> &dst) {
        float sigma = std::max(.7f, 4.f * static_cast<float>(vertical ? h : w) / 2048);
        int radius = static_cast<int>(std::ceil(3 * sigma));
        std::array<float, 25> weights{};
        float sum = 0;
        for (int k = -radius; k <= radius; ++k) {
            float d = static_cast<float>(k) / sigma;
            weights[k + radius] = std::exp(-.5f * d * d);
            sum += weights[k + radius];
        }
        for (int k = 0; k <= 2 * radius; ++k)
            weights[k] *= (vertical ? 1 : inv) / sum;
        const int extent = static_cast<int>(vertical ? h : w);
        std::vector<int> address_table(static_cast<std::size_t>(extent + 2 * radius));
        for (int i = -radius; i < extent + radius; ++i)
            address_table[i + radius] = static_cast<int>(address(i, extent, vertical ? t.wrap_v : t.wrap_u));
        parallel(
            h, threads,
            [&](std::size_t row) {
                for (unsigned x = 0; x < w; ++x) {
                    Vec3f result{};
                    const auto start = vertical ? row : static_cast<std::size_t>(x);
                    for (int k = 0; k <= 2 * radius; ++k) {
                        int v = address_table[start + k];
                        if (v < 0)
                            continue;
                        const auto idx = vertical ? static_cast<std::size_t>(v) * w + x
                                                  : row * w + static_cast<unsigned>(v);
                        result = result + src[idx] * weights[k];
                    }
                    dst[row * w + x] = result;
                }
            },
            8);
    };
    blur(false, map.tensor, image);
    blur(true, image, map.tensor);
    return map;
}
Vec3f sample_tensor(const TensorMap &m, Vec2f uv) {
    if (m.tensor.empty())
        return {};
    auto p = pixel_coords(uv, m.w, m.h, m.wu, m.wv);
    auto at = [&](std::int64_t x, std::int64_t y) {
        x = address(x, m.w, m.wu);
        y = address(y, m.h, m.wv);
        return x < 0 || y < 0 ? Vec3f{} : m.tensor[static_cast<std::size_t>(y) * m.w + x];
    };
    return (at(p.x, p.y) * (1 - p.u) + at(p.x + 1, p.y) * p.u) * (1 - p.v) +
           (at(p.x, p.y + 1) * (1 - p.u) + at(p.x + 1, p.y + 1) * p.u) * p.v;
}
struct Basis {
    Vec3f u, v;
};
struct Line {
    Vec3f axis;
    float weight;
};
Line projected_line(Vec3f tensor, const std::array<Vec2f, 3> &uv, Vec3f e1, Vec3f e2, Vec3f n) {
    float trace = tensor.x + tensor.z;
    if (trace < 1e-6f)
        return {};
    float du1 = uv[1].x - uv[0].x, dv1 = uv[1].y - uv[0].y, du2 = uv[2].x - uv[0].x, dv2 = uv[2].y - uv[0].y;
    float det = du1 * dv2 - du2 * dv1;
    if (std::abs(det) < 1e-10f)
        return {};
    float diff = tensor.x - tensor.z, disc = std::hypot(diff, 2 * tensor.y);
    float theta = .5f * std::atan2(2 * tensor.y, diff) + .5f * pi;
    auto a = (e1 * dv2 - e2 * dv1) * std::cos(theta) + (e2 * du1 - e1 * du2) * std::sin(theta);
    return {unit(project(a * (1 / det), n)), clamp01(disc / trace) * clamp01(trace / .04f)};
}
Line curvature_line(const Basis &b, Vec3f e1, Vec3f e2, Vec3f dn1, Vec3f dn2, float radius) {
    const float x1 = dot(e1, b.u), y1 = dot(e1, b.v), x2 = dot(e2, b.u), y2 = dot(e2, b.v),
                det = x1 * y2 - y1 * x2;
    if (std::abs(det) < 1e-16f)
        return {};
    // S = -dN/dP in an orthonormal triangle basis. Symmetrize the noisy estimate.
    auto col0 = (dn2 * y1 - dn1 * y2) * (1 / det), col1 = (dn1 * x2 - dn2 * x1) * (1 / det);
    float a = dot(col0, b.u), off = .5f * (dot(col0, b.v) + dot(col1, b.u)), c = dot(col1, b.v);
    float disc = std::hypot(a - c, 2 * off), k0 = .5f * (a + c + disc), k1 = .5f * (a + c - disc);
    float angle = .5f * std::atan2(2 * off, a - c);
    if (std::abs(k1) < std::abs(k0))
        angle += .5f * pi;
    float contrast = std::abs(std::abs(k0) - std::abs(k1));
    return {b.u * std::cos(angle) + b.v * std::sin(angle),
            contrast / (std::abs(k0) + std::abs(k1) + .2f / std::max(radius, .01f))};
}
Line blend_lines(const Basis &b, std::initializer_list<Line> lines) {
    float xx = 0, xy = 0, weight = 0;
    for (const auto &line : lines) {
        float x = dot(b.u, line.axis), y = dot(b.v, line.axis);
        xx += line.weight * (x * x - y * y);
        xy += line.weight * 2 * x * y;
        weight += line.weight;
    }
    if (weight < 1e-9f)
        return {b.u, 0};
    float theta = .5f * std::atan2(xy, xx);
    return {b.u * std::cos(theta) + b.v * std::sin(theta), clamp01(std::hypot(xx, xy) / (weight + .12f))};
}
} // namespace

Vec3f neural_tangent(const MtgNeuralFlowPriorV1 &prior, std::size_t face, Vec3f normal) noexcept {
    if (prior.face_confidence[face] < prior.flow_min_confidence)
        return {};
    const auto *xyz = prior.face_dir_canonical_xyz + 3 * face;
    const float scale = std::max({std::abs(xyz[0]), std::abs(xyz[1]), std::abs(xyz[2])});
    if (scale == 0.f)
        return {};
    const auto d = project({xyz[0] / scale, xyz[1] / scale, xyz[2] / scale}, normal);
    const float length = norm(d);
    return length > 1e-5f ? d * (1.f / length) : Vec3f{};
}

float sample_opacity(const MtgTextureView &t, Vec2f uv) noexcept {
    const auto p = pixel_coords(uv, t.width, t.height, t.wrap_u, t.wrap_v);
    const auto alpha = [&](int dx, int dy) {
        const auto *rgba = texel_address(t, p.x + dx, p.y + dy);
        return rgba ? clamp01(rgba[3]) : 0.f; // CLIP outside, never gamma decode alpha.
    };
    return std::lerp(std::lerp(alpha(0, 0), alpha(1, 0), p.u),
                     std::lerp(alpha(0, 1), alpha(1, 1), p.u), p.v);
}

LinearRgb sample_base_color(const MeshView &mesh, const SurfaceRef &ref, LinearRgb fallback) noexcept {
    if (ref.face < 0 || static_cast<std::size_t>(ref.face) >= mesh.triangle_indices.size() / 3)
        return fallback;
    const int index = material_index(mesh, ref.face);
    const auto *m = index >= 0 && static_cast<std::size_t>(index) < mesh.materials.size()
                        ? &mesh.materials[index]
                        : nullptr;
    const auto offset = static_cast<std::size_t>(ref.face) * 3;
    const auto b = ref.barycentric;
    if (m && m->base_color && !mesh.triangle_uv.empty()) {
        const auto uv = interpolate(face_uv(mesh.triangle_uv, ref.face), b);
        if (std::isfinite(uv.x) && std::isfinite(uv.y)) {
            auto rgb = lookup(*m->base_color, uv);
            return {rgb.x, rgb.y, rgb.z};
        }
    }
    if (!mesh.colors_rgba.empty() && mesh.color_domain != MTG_COLOR_NONE) {
        LinearRgb rgb{};
        const float w[3]{b.x, b.y, b.z};
        for (int k = 0; k < 3; ++k) {
            const auto row = mesh.color_domain == MTG_COLOR_CORNER
                                 ? offset + k
                                 : static_cast<std::size_t>(mesh.triangle_indices[offset + k]);
            for (int j = 0; j < 3; ++j)
                rgb[j] += mesh.colors_rgba[4 * row + j] * w[k];
        }
        return rgb;
    }
    return m ? LinearRgb{m->base_color_linear_rgb[0], m->base_color_linear_rgb[1],
                         m->base_color_linear_rgb[2]}
             : fallback;
}
Vec3f hinge_transport(const SourceAnalysis &s, HalfEdgeId from, Vec3f tangent) noexcept {
    if (from < 0 || static_cast<std::size_t>(from) >= s.topology.twin.size())
        return {};
    const auto other = s.topology.twin[from];
    auto f = from / 3, k = from % 3;
    auto n = s.faces[f].normal;
    tangent = project(tangent, n);
    if (other < 0)
        return tangent;
    auto tri = s.mesh.triangles[f];
    auto edge = unit(s.mesh.vertices[tri[(k + 2) % 3]] - s.mesh.vertices[tri[(k + 1) % 3]]);
    const auto next = s.faces[other / 3].normal;
    // The signed dihedral maps (edge, n x edge) onto (edge, next x edge).
    return edge * dot(tangent, edge) + cross(next, edge) * dot(tangent, cross(n, edge));
}

namespace {
struct MaterialTensors {
    int color{-1}, normal{-1};
};
struct TextureEvidence {
    std::vector<MaterialTensors> slots;
    std::vector<TensorMap> maps;
};
TextureEvidence prepare_textures(const MeshView &mesh, const SolveOptions &options, std::size_t faces) {
    TextureEvidence result;
    result.slots.resize(mesh.materials.size());
    std::vector<const MtgTextureView *> images;
    auto register_view = [&](const MtgTextureView *t) {
        if (!t)
            return -1;
        auto iter = std::find(images.begin(), images.end(), t);
        if (iter != images.end())
            return static_cast<int>(iter - images.begin());
        images.push_back(t);
        return static_cast<int>(images.size() - 1);
    };
    for (std::size_t i = 0; i < mesh.materials.size(); ++i) {
        auto &slot = result.slots[i];
        const auto &m = mesh.materials[i];
        if (!mesh.triangle_uv.empty())
            slot.color = register_view(m.base_color);
        if (!mesh.normal_triangle_uv.empty() || !mesh.triangle_uv.empty())
            slot.normal = register_view(m.normal_gl);
    }
    unsigned resolution = faces >= 500000 ? 2048u : 1024u;
    if (options.flow_precision == MTG_FLOW_COARSE)
        resolution /= 2;
    if (options.flow_precision == MTG_FLOW_FINE)
        resolution = 2048;
    // Share a bounded total tensor budget between distinct atlases.
    if (!images.empty())
        resolution = std::min(
            resolution,
            std::max(32u, static_cast<unsigned>(std::sqrt(16777216. / static_cast<double>(images.size())))));
    for (const auto *t : images)
        result.maps.push_back(make_tensor(*t, resolution, options.thread_count));
    return result;
}
Line texture_line(const MeshView &mesh, const TextureEvidence &evidence, FaceId f, Vec3f e1, Vec3f e2,
                  Vec3f normal, const Basis &basis) {
    int slot = material_index(mesh, f);
    if (slot < 0)
        return {};
    auto [color, ngl] = evidence.slots[slot];
    if (color < 0 && ngl < 0)
        return {};
    std::array<Vec2f, 3> uv{};
    Vec3f jc{}, jn{};
    if (color >= 0) {
        uv = face_uv(mesh.triangle_uv, f);
        jc = sample_tensor(evidence.maps[color], interpolate(uv, centroid_weights));
    }
    if (ngl < 0)
        return projected_line(jc, uv, e1, e2, normal);
    auto nuv = face_uv(mesh.normal_triangle_uv.empty() ? mesh.triangle_uv : mesh.normal_triangle_uv, f);
    jn = sample_tensor(evidence.maps[ngl], interpolate(nuv, centroid_weights));
    if (color < 0)
        return projected_line(jn, nuv, e1, e2, normal);
    bool same = true;
    for (int k = 0; k < 3; ++k)
        same = same && uv[k].x == nuv[k].x && uv[k].y == nuv[k].y;
    if (same)
        return projected_line(jc * .45f + jn * .55f, uv, e1, e2, normal);
    // Independent material charts need a common tangent basis before fusion.
    auto a = projected_line(jc, uv, e1, e2, normal), b = projected_line(jn, nuv, e1, e2, normal);
    a.weight *= .45f;
    b.weight *= .55f;
    return blend_lines(basis, {a, b});
}
std::vector<Vec3f> vertex_normals(const SourceAnalysis &s, unsigned threads) {
    std::vector<Vec3f> normals(s.mesh.vertices.size());
    // Accumulate in input order for identical sums at any worker count.
    for (std::size_t i = 0; i < s.faces.size(); ++i) {
        const auto &face = s.faces[i];
        if (face.classification != FaceClass::exterior)
            continue;
        auto n = face.normal * face.twice_area;
        for (auto id : s.mesh.triangles[i]) {
            auto &sum = normals[s.topology.welded_vertex[id]];
            sum = sum + n;
        }
    }
    parallel(normals.size(), threads, [&](std::size_t i) { normals[i] = unit(normals[i]); });
    return normals;
}

// Reconnect UV cuts for measurement only. The manifold used for tracing
// deliberately cuts non-manifold edges; duplicate UV and normal vertices must not
// bias the fitted collar.
void detect_tail_ties(const SourceAnalysis &s, FlowAndFeatures &out) {
    if (out.has_updo_bun)
        return;
    const float r = s.cranial.skull_radius;
    const auto head = s.cranial.head_center;
    const auto &m = s.mesh;
    auto parent = s.topology.welded_vertex;
    auto find = [&](VertexId v) {
        while (v != parent[v]) {
            parent[v] = parent[parent[v]];
            v = parent[v];
        }
        return v;
    };
    for (const auto &t : m.triangles)
        for (int k = 1; k < 3; ++k) {
            const auto a = find(t[0]), b = find(t[k]);
            parent[std::max(a, b)] = std::min(a, b);
        }
    struct PieceMeasure {
        std::vector<FaceId> faces;
        float cap{}, hanging{}, bottom{INFINITY}, top{-INFINITY}, braid{};
        Aabb bounds{empty_bounds()};
    };
    std::map<VertexId, PieceMeasure> pieces;
    for (FaceId i = 0; i < FaceId(s.faces.size()); ++i) {
        const auto &f = s.faces[i];
        if (f.classification == FaceClass::degenerate)
            continue;
        auto &piece = pieces[find(m.triangles[i][0])];
        piece.faces.push_back(i);
        const auto q = (center(m, i) - head) * (1.f / r);
        expand(piece.bounds, q);
        if (f.classification != FaceClass::exterior)
            continue;
        const float area = f.twice_area / (2.f * r * r);
        if (q.x < .65f && q.z > -.7f && norm(q) < 1.46f)
            piece.cap += area;
        if (std::hypot(q.x, q.y) > 1.32f && q.x < .15f) {
            piece.hanging += area;
            piece.bottom = std::min(piece.bottom, q.z);
            piece.top = std::max(piece.top, q.z);
            const auto id = out.feature_by_face[i];
            if (id >= 0 && out.features[id].kind == FeatureKind::braid_lobe)
                piece.braid += area;
        }
    }
    const PieceMeasure *dome = nullptr;
    std::vector<const PieceMeasure *> tails;
    for (const auto &[id, p] : pieces) {
        if (!dome || p.cap > dome->cap)
            dome = &p;
        if (p.hanging > .55f && p.top - p.bottom > .85f && p.braid < .05f * p.hanging)
            tails.push_back(&p);
    }
    if (tails.empty() || !dome || dome->cap < 1.f)
        return;

    // Fit the plane of a thin annulus by inverse iteration on its second
    // moment. Require radial support all the way around, not a patch at the
    // apex of an arch. The normal points from the scalp into the free tail.
    for (const auto &[id, band] : pieces) {
        const auto box = band.bounds;
        const auto mid = (box.min + box.max) * .5f;
        if (band.faces.size() < 12 || norm(box.max - box.min) > .68f || norm(mid) < .96f || norm(mid) > 1.65f ||
            mid.x > .12f || mid.z < -.55f)
            continue;
        std::vector<VertexId> vertices;
        for (auto i : band.faces)
            for (auto j : m.triangles[i])
                vertices.push_back(s.topology.welded_vertex[j]);
        std::ranges::sort(vertices);
        vertices.erase(std::unique(vertices.begin(), vertices.end()), vertices.end());
        const float weight = 1.f / float(vertices.size());
        Vec3f c{};
        for (auto j : vertices)
            c = c + (m.vertices[j] - head) * weight;
        Vec3f x{}, y{}, z{};
        for (auto j : vertices) {
            const auto q = (m.vertices[j] - head - c) * (1.f / r);
            const auto w = q * weight;
            x = x + w * q.x;
            y = y + w * q.y;
            z = z + w * q.z;
        }
        auto axis = unit(c);
        for (int k = 0; k < 4; ++k)
            axis = unit(cross(y, z) * axis.x + cross(z, x) * axis.y + cross(x, y) * axis.z);
        if (dot(axis, unit(c)) < .70f)
            continue;
        const auto u = unit(project(std::abs(axis.x) < .8f ? Vec3f{1, 0, 0} : Vec3f{0, 1, 0}, axis));
        const auto v = cross(axis, u);
        float radius = 0.f, variance = 0.f, depth = 0.f;
        std::array<bool, 12> sectors{};
        for (auto j : vertices) {
            const auto q = m.vertices[j] - head - c;
            const float w = weight;
            const float rho = norm(project(q, axis));
            radius += rho * w;
            variance += rho * rho * w;
            depth += dot(q, axis) * dot(q, axis) * w;
            const float angle = std::atan2(dot(q, v), dot(q, u));
            sectors[std::clamp(int((angle / pi + 1.f) * 6.f), 0, 11)] = true;
        }
        if (radius < .04f * r || radius > .21f * r || variance > 1.035f * radius * radius ||
            depth > .06f * radius * radius || std::ranges::count(sectors, true) < 11)
            continue;
        for (auto tail : tails) {
            float throat = 0.f, flared_area = 0.f;
            for (auto i : tail->faces) {
                if (s.faces[i].classification != FaceClass::exterior)
                    continue;
                const auto q = center(m, i) - head - c;
                const float t = dot(q, axis), d = norm(project(q, axis));
                if (std::abs(t) < .6f * radius && d < 1.12f * radius)
                    throat += s.faces[i].twice_area;
                if (t > radius && t < .6f * r && d < .45f * r)
                    flared_area += s.faces[i].twice_area;
            }
            if (throat > .25f * radius * radius && flared_area > .12f * r * r &&
                std::ranges::none_of(out.tail_ties,
                                     [&](const TailTie &t) { return norm(c - t.center) < 3.f * radius; })) {
                out.tail_ties.push_back({c, axis, radius});
                break;
            }
        }
    }
    std::ranges::sort(out.tail_ties, {}, [](const TailTie &t) { return t.center.y; });
    if (!out.tail_ties.empty())
        for (auto i : dome->faces)
            if (s.faces[i].classification == FaceClass::exterior)
                out.tail_cap.push_back(i);
}

void initialize_flow(const SourceAnalysis &s, const MeshView &mesh, const SolveOptions &options,
                     FlowAndFeatures &out, const MtgNeuralFlowPriorV1 *prior) {
    std::atomic_uint32_t faces_used{}, cut_edges_overridden{};
    auto textures = prepare_textures(mesh, options, s.faces.size());
    auto normals = vertex_normals(s, options.thread_count);
    const float r = s.cranial.skull_radius;
    const auto pulls_to_bun = [&](Vec3f p) {
        const auto q = p - s.cranial.head_center;
        return out.gather_domain(q, r) && norm(p - out.updo_gather) > .36f * r;
    };
    out.flow.resize(s.faces.size());
    parallel(s.faces.size(), options.thread_count, [&](std::size_t i) {
        auto &flow = out.flow[i];
        const auto &info = s.faces[i];
        if (info.classification != FaceClass::exterior) {
            flow.cut_edges = 7;
            return;
        }
        auto f = static_cast<int>(i);
        auto tri = s.mesh.triangles[i];
        auto p = center(s.mesh, f);
        auto e1 = s.mesh.vertices[tri[1]] - s.mesh.vertices[tri[0]],
             e2 = s.mesh.vertices[tri[2]] - s.mesh.vertices[tri[0]];
        const auto n = info.normal;
        Basis basis{unit(e1), {}};
        basis.v = cross(n, basis.u);
        auto n0 = normals[s.topology.welded_vertex[tri[0]]];
        auto curv = curvature_line(basis, e1, e2, normals[s.topology.welded_vertex[tri[1]]] - n0,
                                   normals[s.topology.welded_vertex[tri[2]]] - n0, r);
        auto tex = texture_line(mesh, textures, f, e1, e2, n, basis);
        auto roof = s.cranial.crown_center;
        roof.y = s.parting.at(p.x).y;
        if (s.parting.mode == MTG_PART_WHORL) {
            roof.x = s.parting.whorl_center.x;
            roof.y = s.parting.whorl_center.y;
        }
        const bool pulled_to_bun = pulls_to_bun(p);
        auto fallback = pulled_to_bun
                            ? unit(project(out.updo_gather - p, n))
                            : unit(project(p - roof + Vec3f{0, 0, -.30f * r}, n));
        if (norm(fallback) < .1f)
            fallback = basis.u;
        Line line{};
        if (prior) {
            auto d = neural_tangent(*prior, i, n);
            if (dot(d, d) > 0.f) {
                const float conf = prior->face_confidence[i];
                // Preserve crisp strip/tube-parallel curvature or texture lines where intrinsic
                // anisotropy is strong; let neural tangent dominate on flat/untextured/ambiguous faces.
                const float intrinsic_strength = clamp01(std::max(curv.weight, tex.weight));
                const float neural_weight =
                    prior->flow_blend_weight * conf * (1.f - .80f * intrinsic_strength);
                line = blend_lines(basis, {curv, tex, {d, neural_weight}, {fallback, .13f}});
                faces_used.fetch_add(1, std::memory_order_relaxed);
            } else {
                line = blend_lines(basis, {curv, tex, {fallback, .13f}});
            }
        } else {
            line = blend_lines(basis, {curv, tex, {fallback, .13f}});
        }
        flow.tangent_axis = line.axis;
        flow.coherence = line.weight;
        for (int k = 0; k < 3; ++k) {
            const auto slot = 3 * i + k;
            auto h = s.topology.twin[slot];
            bool cut = h < 0;
            if (!cut) {
                int g = h / 3;
                auto q = center(s.mesh, g);
                const float facing = dot(n, s.faces[g].normal);
                // Welded neighbors meet at the hinge. Centroid separation grows with
                // triangle size and measures no depth gap across that shared edge.
                if (prior) {
                    const float left = prior->halfedge_cut_prob[slot], right = prior->halfedge_cut_prob[h];
                    const bool left_valid = left >= 0.f && left <= 1.f;
                    const bool right_valid = right >= 0.f && right <= 1.f;
                    if (left_valid || right_valid) {
                        const float pair_prob = left_valid && right_valid ? .5f * (left + right)
                                                                         : (left_valid ? left : right);
                        const bool first = slot < std::size_t(h);
                        // Exact reciprocal dihedral convexity along directed shared edge (k+1)->(k+2):
                        // positive = convex ridge (allow neural model to protect anime hard ridges);
                        // non-positive = concave valley; facing < 0.05 = extreme back-fold (always cut).
                        const auto edge_vec =
                            s.mesh.vertices[tri[(k + 2) % 3]] - s.mesh.vertices[tri[(k + 1) % 3]];
                        const float dihedral_sin = dot(cross(n, s.faces[g].normal), edge_vec);
                        const bool backfold_or_concave =
                            facing < .05f || (facing < .40f && dihedral_sin <= 0.f);
                        // Evaluate the part in the same order on both sides. Suppress it
                        // only when both banks feed the bun; the cut must be reciprocal.
                        cut = backfold_or_concave || pair_prob >= prior->cut_threshold ||
                              (!(pulled_to_bun && pulls_to_bun(q)) &&
                               (first ? crosses_part(s, p, q) : crosses_part(s, q, p)));
                        if (first)
                            cut_edges_overridden.fetch_add(1, std::memory_order_relaxed);
                        if (cut)
                            flow.cut_edges |= static_cast<std::uint8_t>(1u << k);
                        continue;
                    }
                }
                cut = facing < .40f || (!pulled_to_bun && crosses_part(s, p, q));
            }
            if (cut)
                flow.cut_edges |= static_cast<std::uint8_t>(1u << k);
        }
    });
    if (prior)
        out.neural_usage = {faces_used.load(std::memory_order_relaxed),
                            cut_edges_overridden.load(std::memory_order_relaxed)};
    // Double buffering avoids cross-thread feedback. Compare unoriented lines in
    // the receiving triangle's tangent plane, keeping all physical cuts intact.
    std::vector<Vec3f> next(out.flow.size());
    for (int pass = 0; pass < 3; ++pass) {
        parallel(out.flow.size(), options.thread_count, [&](std::size_t i) {
            const auto &flow = out.flow[i];
            if (flow.cut_edges == 7) {
                next[i] = flow.tangent_axis;
                return;
            }
            auto sum = flow.tangent_axis * (1 + 2 * flow.coherence);
            for (int k = 0; k < 3; ++k)
                if (!(flow.cut_edges & (1u << k))) {
                    auto h = s.topology.twin[3 * i + k];
                    const auto &nb = out.flow[h / 3];
                    auto t = hinge_transport(s, h, nb.tangent_axis);
                    float agree = dot(t, flow.tangent_axis);
                    float weight = (.2f + .8f * nb.coherence) * (.25f + .75f * std::abs(agree));
                    sum = sum + t * (agree < 0 ? -weight : weight);
                }
            next[i] = unit(sum);
        });
        parallel(out.flow.size(), options.thread_count,
                 [&](std::size_t i) { out.flow[i].tangent_axis = next[i]; });
    }
}

// Macroscopic shape evidence is accumulated per connected piece in height
// slices. Winding and alternating handedness distinguish helical and woven
// pieces from straight side curtains of similar bounding dimensions.
struct Piece {
    Aabb box = empty_bounds();
    double area{};
    std::vector<Vec3f> slices;
    float winding{}, alternating{};
};
std::vector<Piece> describe_pieces(const SourceAnalysis &s, const FlowAndFeatures &out) {
    std::vector<Piece> pieces;
    for (std::size_t i = 0; i < s.faces.size(); ++i) {
        const auto &f = s.faces[i];
        if (f.classification != FaceClass::exterior)
            continue;
        if (pieces.size() <= static_cast<std::size_t>(f.component))
            pieces.resize(static_cast<std::size_t>(f.component) + 1);
        auto &piece = pieces[f.component];
        piece.area += f.twice_area;
        for (auto id : s.mesh.triangles[i])
            expand(piece.box, s.mesh.vertices[id]);
    }
    const float r = s.cranial.skull_radius;
    for (auto &piece : pieces)
        if (piece.area > .025 * r * r && piece.box.max.z - piece.box.min.z > .5f * r)
            piece.slices.resize(16);
    auto station = [](const Piece &piece, float z) {
        return std::clamp(static_cast<int>(16 * (z - piece.box.min.z) / (piece.box.max.z - piece.box.min.z)),
                          0, 15);
    };
    for (std::size_t i = 0; i < s.faces.size(); ++i) {
        const auto &f = s.faces[i];
        if (f.classification != FaceClass::exterior)
            continue;
        auto &piece = pieces[f.component];
        if (piece.slices.empty())
            continue;
        auto p = center(s.mesh, static_cast<int>(i));
        auto &bin = piece.slices[station(piece, p.z)];
        bin = bin + Vec3f{p.x, p.y, 1} * f.twice_area;
    }
    for (auto &piece : pieces)
        if (!piece.slices.empty()) {
            for (auto &b : piece.slices)
                if (b.z > 0) {
                    b.x /= b.z;
                    b.y /= b.z;
                }
        }
    for (std::size_t i = 0; i < s.faces.size(); ++i) {
        const auto &f = s.faces[i];
        if (f.classification != FaceClass::exterior)
            continue;
        auto &piece = pieces[f.component];
        if (piece.slices.empty())
            continue;
        auto p = center(s.mesh, static_cast<int>(i));
        const auto bin = piece.slices[station(piece, p.z)];
        const auto radial = unit({p.x - bin.x, p.y - bin.y, 0});
        const auto azimuth = Vec3f{-radial.y, radial.x, 0};
        auto t = out.flow[i].tangent_axis;
        float helix = 2 * dot(t, azimuth) * t.z;
        if (helix >= 0)
            piece.winding += helix * f.twice_area;
        else
            piece.alternating -= helix * f.twice_area;
    }
    for (auto &piece : pieces) {
        auto a = piece.winding, b = piece.alternating;
        piece.winding = static_cast<float>(std::abs(a - b) / std::max(1e-15, piece.area));
        piece.alternating = static_cast<float>(2 * std::min(a, b) / std::max(1e-15, piece.area));
    }
    return pieces;
}
void detect_updo_bun(const SourceAnalysis &s, FlowAndFeatures &out) {
    const float r = s.cranial.skull_radius;
    const auto hc = s.cranial.head_center;
    const float roof = s.scalp.is_explicit ? s.source_crown_roof_z : s.scalp.bvh.nodes.front().bounds.max.z;
    // Find a compact projection with an exposed underside. Its center can
    // sit above the crown or off to one side of the rear of the cap.
    Vec3f peak{};
    peak.z = roof + .23f * r;
    for (FaceId i = 0; i < FaceId(s.faces.size()); ++i) {
        if (s.faces[i].classification != FaceClass::exterior)
            continue;
        const auto p = center(s.mesh, i);
        const auto q = p - hc;
        if (p.z > peak.z && q.x < .26f * r && q.x > -1.75f * r && std::abs(q.y) < 1.53f * r)
            peak = p;
    }
    if (peak.z <= roof + .23f * r)
        return;
    double area = 0., overhang = 0., rear_underside = 0.;
    Vec3f sum{};
    auto box = empty_bounds();
    for (FaceId i = 0; i < FaceId(s.faces.size()); ++i) {
        const auto &face = s.faces[i];
        if (face.classification != FaceClass::exterior)
            continue;
        const auto p = center(s.mesh, i);
        const auto rel = p - hc;
        if (rel.x < -.52f * r && rel.z > .26f * r && std::abs(rel.y) < 1.5f * r &&
            norm(rel) > 1.37f * r && face.normal.z < -.23f && dot(face.normal, unit(rel)) > .05f)
            rear_underside += face.twice_area;
        if (p.z < std::max(roof + .10f * r, peak.z - .99f * r) ||
            std::hypot(p.x - peak.x, p.y - peak.y) > .82f * r)
            continue;
        expand(box, p);
        area += face.twice_area;
        sum = sum + p * face.twice_area;
        if (face.normal.z < -.18f)
            overhang += face.twice_area;
    }
    const auto extent = box.max - box.min;
    if (rear_underside < .70 * r * r || area < 1.12 * r * r || overhang < .14 * r * r || overhang < .043 * area ||
        std::min(extent.x, extent.y) < .33f * r || extent.z < .23f * r)
        return;
    const auto axis = unit(peak - hc);
    const auto side = unit(project({0, 1, 0}, axis));
    const auto cross_axis = cross(axis, side);
    const auto centroid = sum * float(1. / area);
    Vec3f coil_center{};
    unsigned best = 0;
    for (float delta : {0.f, -.12f, .12f, -.24f}) {
        const auto p = centroid + axis * (delta * r);
        unsigned occupied = 0;
        for (int j = 0; j < 12; ++j) {
            const float angle = float(j) * pi / 6.f;
            const auto direction = side * std::cos(angle) + cross_axis * std::sin(angle);
            const auto wall = ray_cast(s.mesh, s.exterior_bvh, p, direction, .78f * r);
            occupied += wall && dot(wall->normal, direction) > .23f;
        }
        if (occupied > best) {
            coil_center = p;
            best = occupied;
        }
    }
    if (best < 7)
        return;
    out.has_updo_bun = true;
    out.updo_center = coil_center;
    out.updo_gather = coil_center - axis * (.36f * r);
    out.updo_coil_reach = std::clamp(.60f * norm(extent), .45f * r, .85f * r);
}
std::optional<ScalpPin> flow_scalp_pin(const SourceAnalysis &s, Vec3f p, Vec3f normal, float reach) {
    if (!s.scalp.is_explicit)
        return pin_to_scalp(s.scalp, p);
    const bool use_hint = dot(normal, normal) > .25f;
    const auto hit = project_explicit_scalp(s.scalp, p, reach,
        {invalid_id, use_hint ? normal : Vec3f{}, use_hint ? .12f : -1.f, s.frame.scene_mm(.05f)});
    return hit ? std::optional(hit->pin) : std::nullopt;
}

void find_raised_stems(const SourceAnalysis &s, const std::vector<Piece> &pieces, FlowAndFeatures &out) {
    const float r = s.cranial.skull_radius;
    const float roof = s.scalp.is_explicit ?
        std::min(s.source_crown_roof_z, s.scalp.bvh.nodes.front().bounds.max.z) :
        s.scalp.bvh.nodes.front().bounds.max.z;
    const auto center0 = s.cranial.head_center;
    std::vector<std::uint8_t> candidates(pieces.size());
    out.raised_stems.assign(pieces.size(), invalid_id);
    std::vector<float> score(pieces.size(), INFINITY);
    for (std::size_t i = 0; i < pieces.size(); ++i) {
        const auto &b = pieces[i].box;
        const auto extent = b.max - b.min;
        candidates[i] = b.max.z > roof + .23f * r && b.min.z > roof - .46f * r &&
            std::max({extent.x, extent.y, extent.z}) < 1.95f * r && pieces[i].area > .007f * r * r;
    }
    for (FaceId f = 0; f < FaceId(s.faces.size()); ++f) {
        const auto &face = s.faces[f];
        if (face.classification != FaceClass::exterior || !candidates[face.component])
            continue;
        const auto p = center(s.mesh, f);
        // A short, isolated crest can sit on a thick forelock rather than
        // directly on the fitted scalp. Require the whole piece above the
        // roof shoulder, and keep the supported approach test below.
        const auto span = pieces[face.component].box.max - pieces[face.component].box.min;
        const bool compact = !out.retain_braid_graph && !s.scalp.is_explicit && !out.has_updo_bun && span.z > .48f * r &&
            std::max(span.x, span.y) < .80f * r && pieces[face.component].box.min.z > roof - .16f * r;
        if (p.z > roof + .13f * r || std::hypot(p.x - center0.x, p.y - center0.y) > (compact ? 1.05f : .89f) * r)
            continue;
        const auto pin = flow_scalp_pin(s, p, {}, (s.scalp.is_explicit ? authored_roof_reach : .23f) * r);
        if (!pin)
            continue;
        const auto root = scalp_pin_position(s.scalp, *pin);
        const float gap = norm(p - root);
        const float cost = gap + .13f * norm(p - s.cranial.crown_center);
        if (cost < score[face.component] && ((gap < (compact ? .38f : .23f) * r && scalp_approach_supported(s, root, p)) ||
            (s.scalp.is_explicit && authored_root_entry_supported(s, *pin, {p, face.normal, {f, centroid_weights}})))) {
            out.raised_stems[face.component] = f;
            score[face.component] = cost;
        }
    }
}

// A crest need not be a disconnected mesh object. Restrict the axial graph
// to the connected protrusion above the fitted cap; a broad crown or tie is
// left to its regular surface flow.
void find_connected_crests(const SourceAnalysis &s, FlowAndFeatures &out) {
    const float r = s.cranial.skull_radius;
    const float roof = s.scalp.is_explicit ?
        std::min(s.source_crown_roof_z, s.scalp.bvh.nodes.front().bounds.max.z) :
        s.scalp.bvh.nodes.front().bounds.max.z;
    const auto head = s.cranial.head_center;
    std::vector<std::pair<float, FaceId>> peaks;
    for (FaceId i = 0; i < FaceId(s.faces.size()); ++i) {
        const auto &face = s.faces[i];
        if (face.classification != FaceClass::exterior || out.raised_stems[face.component] >= 0)
            continue;
        const auto p = center(s.mesh, i);
        if (p.z > roof + .34f * r && std::hypot(p.x - head.x, p.y - head.y) < .64f * r)
            peaks.emplace_back(-p.z, i);
    }
    if (peaks.empty())
        return;
    std::sort(peaks.begin(), peaks.end());
    std::vector<bool> visited(s.faces.size());
    std::vector<FaceId> part;
    for (const auto &[height, seed] : peaks) {
        if (visited[seed])
            continue;
        const auto peak = center(s.mesh, seed);
        visited[seed] = true;
        part.assign(1, seed);
        Aabb bounds = empty_bounds();
        float area = 0.f;
        for (std::size_t j = 0; j < part.size(); ++j) {
            const auto face = part[j];
            const auto p = center(s.mesh, face);
            expand(bounds, p);
            area += .5f * s.faces[face].twice_area;
            for (int k = 0; k < 3; ++k) {
                const auto next = s.topology.twin[3 * std::size_t(face) + k];
                if (next < 0 || visited[next / 3])
                    continue;
                const auto q = center(s.mesh, next / 3);
                if (q.z < roof + .028f * r || std::hypot(q.x - peak.x, q.y - peak.y) > .69f * r)
                    continue;
                visited[next / 3] = true;
                part.push_back(next / 3);
            }
        }
        const auto size = bounds.max - bounds.min;
        if (part.size() < 16 || size.z < .22f * r || std::max(size.x, size.y) > .95f * r || area > 1.08f * r * r)
            continue;
        FaceId stem = invalid_id;
        float nearest = (s.scalp.is_explicit ? authored_roof_reach : .22f) * r;
        for (auto face : part) {
            const auto p = center(s.mesh, face);
            if (p.z > roof + .12f * r)
                continue;
            if (const auto pin = flow_scalp_pin(s, p, s.faces[face].normal, nearest)) {
                const auto root = scalp_pin_position(s.scalp, *pin);
                const float gap = norm(p - root);
                if (gap < nearest && (scalp_approach_supported(s, root, p) || (s.scalp.is_explicit &&
                    authored_root_entry_supported(s, *pin, {p, s.faces[face].normal, {face, centroid_weights}})))) {
                    stem = face;
                    nearest = gap;
                }
            }
        }
        if (stem < 0)
            continue;
        if (out.raised_region_by_face.empty())
            out.raised_region_by_face.assign(s.faces.size(), invalid_id);
        const auto region = std::int32_t(out.raised_stems.size());
        for (auto face : part)
            out.raised_region_by_face[face] = region;
        out.raised_stems.push_back(stem);
    }
}

FeatureKind classify_feature(Vec3f p, Vec3f n, const FaceFlow &flow, const Piece &piece,
                             const SourceAnalysis &s, const FlowAndFeatures &out) {
    const float r = s.cranial.skull_radius;
    const auto ext = piece.box.max - piece.box.min, mid = (piece.box.max + piece.box.min) * .5f;
    const auto line = flow.tangent_axis;
    float width = std::min(ext.x, ext.y);
    bool appendage = std::abs(mid.y) > .62f * r && ext.z > .70f * r && width < 1.6f * r;
    if (out.has_updo_bun && p.z > s.scalp.bvh.nodes.front().bounds.max.z + .09f * r &&
        norm(p - out.updo_center) < out.updo_coil_reach)
        return FeatureKind::updo_coil;
    // Distinguish a projecting lock from the crown itself. The ellipsoid
    // fitted inside the cavity can sit below every strand on a thick wig.
    float crown = s.scalp.bvh.nodes.front().bounds.max.z + .18f * r;
    if (s.parting.split())
        crown = std::max(crown, s.parting.at(p.x).z + .24f * r);
    if (p.z > crown && std::hypot(p.x, p.y) < .9f * r)
        return FeatureKind::ahoge;
    if (appendage && width < .21f * r && std::max({ext.x, ext.y, ext.z}) > 3.8f * width)
        return FeatureKind::thin_wisp;
    if (appendage && piece.winding > .28f && piece.winding > piece.alternating)
        return FeatureKind::drill;
    const float y = std::abs(p.y) / r, x = p.x / r, z = p.z / r;
    if (x > .20f && y > .46f && y < 1.5f && p.z < s.cavity.brow_hem_z + .20f * r && z > -1.7f)
        return FeatureKind::cheek_petal;
    if (x > .40f && y < 1.05f && z < .90f && n.x > -.10f) {
        if (std::abs(line.y) > .60f && flow.coherence > .47f)
            return FeatureKind::decorative_curl;
        return FeatureKind::bang;
    }
    if ((y > 1.30f || z < -1.8f) && width < .34f * r && ext.z > 2.2f * width)
        return FeatureKind::thin_wisp;
    if (x < -.33f && n.x < .06f && z < .82f)
        return FeatureKind::posterior;
    return FeatureKind::sheet;
}
struct Islands {
    std::vector<int> parent;
    explicit Islands(std::size_t n) : parent(n, -1) {}
    int root(int i) {
        int r = i;
        while (parent[r] >= 0)
            r = parent[r];
        while (i != r) {
            int next = parent[i];
            parent[i] = r;
            i = next;
        }
        return r;
    }
    void join(int i, int j) {
        i = root(i);
        j = root(j);
        if (i == j)
            return;
        if (parent[i] > parent[j] || (parent[i] == parent[j] && i > j))
            std::swap(i, j);
        parent[i] += parent[j];
        parent[j] = i;
    }
};
struct BranchSection {
    Aabb bounds = empty_bounds();
    Vec3f sum{};
    float area{}, plus{}, minus{}, alignment{};
    float normal_xx{}, normal_xy{}, normal_yy{};
    unsigned count{};
    int station{};
    FaceId anchor{invalid_id};
};

// The detector observes a weave only at certain stations. Follow each measured
// lumen through the intervening necks and the free tuft. Keep this identity
// separate from face cuts: a contact is not permission to cross a surface seam.
void track_plaits(const SourceAnalysis &s, const std::vector<BranchSection> &sections,
                  const std::vector<unsigned> &order,
                  const std::vector<unsigned char> &braid, const std::vector<int> &band, float r,
                  std::vector<FaceId> &by_face) {
    struct Track {
        FaceId anchor;
        Vec3f center, step;
        float radius;
        int station;
    };
    std::vector<Track> tracks;
    std::vector<FaceId> owner(sections.size(), invalid_id);
    std::vector<Vec3f> axis(sections.size());
    std::vector<float> envelope(sections.size());
    auto distance = [](Vec3f a, Vec3f b) { return std::hypot(a.x - b.x, a.y - b.y); };
    for (auto first = order.rbegin(); first != order.rend();) {
        const int station = sections[*first].station;
        auto last = first;
        while (last != order.rend() && sections[*last].station == station)
            ++last;
        std::erase_if(tracks, [&](const Track &t) { return t.station - station > 1; });
        for (auto it = first; it != last; ++it) {
            if (!braid[*it])
                continue;
            const auto &sec = sections[*it];
            const auto width = sec.bounds.max - sec.bounds.min;
            const auto radius = .5f * std::max(width.x, width.y);
            auto closest = tracks.end();
            float best = INFINITY;
            for (auto t = tracks.begin(); t != tracks.end(); ++t) {
                const auto gap = distance(t->center + t->step, sec.sum);
                if (gap < best && gap < .5f * (radius + t->radius) + .12f * r) {
                    best = gap;
                    closest = t;
                }
            }
            if (closest == tracks.end()) {
                tracks.push_back({sec.anchor, sec.sum, {}, radius, station});
                closest = tracks.end() - 1;
            }
            owner[*it] = closest->anchor;
        }
        for (auto &t : tracks) {
            Vec3f sum{};
            float area = 0.f;
            const auto predicted = t.center + t.step;
            const float reach = std::clamp(t.radius + .19f * r, .35f * r, .85f * r);
            // A disconnected lobe can rotate from one side of the cord to the
            // other. Estimate the axis from area, not the number of fragments.
            for (auto it = first; it != last; ++it) {
                const auto &sec = sections[*it];
                const auto width = sec.bounds.max - sec.bounds.min;
                if (owner[*it] != t.anchor && (std::max(width.x, width.y) > 2.6f * reach ||
                    distance(predicted, sec.sum) > reach))
                    continue;
                const float weight = sec.area * (owner[*it] == t.anchor ? 4.f : 1.f);
                sum = sum + sec.sum * weight;
                area += weight;
            }
            if (area <= 0.f)
                continue;
            const auto next = sum * (1.f / area);
            if (distance(next, t.center) > .32f * r)
                continue;
            t.step = t.step * .5f + (next - t.center) * .5f;
            t.center = next;
            t.station = station;
        }
        for (auto it = first; it != last; ++it) {
            if (braid[*it])
                continue;
            const auto &sec = sections[*it];
            const auto width = sec.bounds.max - sec.bounds.min;
            float best = INFINITY;
            for (const auto &t : tracks) {
                const float reach = std::clamp(t.radius + .22f * r, .37f * r, .85f * r);
                const auto gap = distance(t.center, sec.sum);
                if (t.station == station && gap < best && gap < reach && std::max(width.x, width.y) < 2.6f * reach) {
                    best = gap;
                    owner[*it] = t.anchor;
                    axis[*it] = t.center;
                    envelope[*it] = reach;
                }
            }
        }
        first = last;
    }
    by_face.resize(band.size(), invalid_id);
    for (std::size_t i = 0; i < band.size(); ++i)
        if (band[i] >= 0) {
            const auto id = band[i];
            if (braid[id] || (owner[id] >= 0 && distance(center(s.mesh, FaceId(i)), axis[id]) < envelope[id]))
                by_face[i] = owner[id];
        }
}

// A tail attached to the crown can share its native component with the entire wig.
// Cut the component into narrow transverse bands and measure only the connected
// cross-section inside each band. Z bands capture hanging lobes and Y bands
// capture lateral whiskers and temple loops which can be almost horizontal.
void classify_branches(const SourceAnalysis &s, const FlowAndFeatures &flow, unsigned threads, bool lateral,
                       std::vector<FeatureKind> &kind, BraidGraph *evidence, std::vector<FaceId> *plaits = nullptr) {
    const auto n = s.faces.size();
    const float r = s.cranial.skull_radius, band_width = .12f * r;
    constexpr int absent = std::numeric_limits<int>::min();
    std::vector<int> band(n, absent);
    parallel(n, threads, [&](std::size_t i) {
        if (s.faces[i].classification != FaceClass::exterior)
            return;
        const auto p = center(s.mesh, static_cast<FaceId>(i));
        // Use complete sections across each lateral station. In Z slices only
        // the upper crown is omitted, where a broad dome cannot resolve into tails.
        if ((lateral && std::abs(p.y) < .72f * r) || (!lateral && p.z > .86f * r))
            return;
        band[i] = static_cast<int>(std::floor((lateral ? p.y : p.z) / band_width));
    });
    Islands connected(n);
    for (int f = 0; f < static_cast<int>(n); ++f)
        if (band[f] != absent)
            for (int k = 0; k < 3; ++k) {
                int edge = s.topology.twin[3 * f + k];
                if (edge < 0)
                    continue;
                int g = edge / 3;
                if (g > f && band[f] == band[g])
                    connected.join(f, g);
            }
    std::vector<BranchSection> sections;
    std::vector<int> ids(n, -1);
    for (int f = 0; f < static_cast<int>(n); ++f)
        if (band[f] != absent) {
            auto root = connected.root(f);
            int &id = ids[root];
            if (id < 0) {
                id = static_cast<int>(sections.size());
                auto &sec = sections.emplace_back();
                sec.station = band[f];
                sec.anchor = f;
            }
            band[f] = id;
            auto &sec = sections[id];
            const auto w = s.faces[f].twice_area;
            auto p = center(s.mesh, f);
            sec.sum = sec.sum + p * w;
            sec.area += w;
            ++sec.count;
            for (auto v : s.mesh.triangles[f])
                expand(sec.bounds, s.mesh.vertices[v]);
        }
    for (auto &sec : sections)
        if (sec.area > 0)
            sec.sum = sec.sum * (1 / sec.area);
    for (int f = 0; f < static_cast<int>(n); ++f)
        if (band[f] != absent) {
            auto &sec = sections[band[f]];
            auto p = center(s.mesh, f) - sec.sum;
            auto t = flow.flow[f].tangent_axis;
            float along = lateral ? t.y : t.z;
            auto az = unit(lateral ? Vec3f{p.z, 0, -p.x} : Vec3f{-p.y, p.x, 0});
            float w = s.faces[f].twice_area;
            float winding = 2 * along * dot(t, az) * w;
            sec.plus += std::max(0.f, winding);
            sec.minus += std::max(0.f, -winding);
            sec.alignment += w * std::abs(along);
        const auto normal = s.faces[f].normal;
        sec.normal_xx += w * normal.x * normal.x;
        sec.normal_xy += w * normal.x * normal.y;
        sec.normal_yy += w * normal.y * normal.y;
        }
    // Require sustained counter-winding on a compact, axially aligned tube.
    // A single cross-section of a wide loose curl can show both helix signs.
    std::vector<unsigned char> braid(sections.size());
    if (!lateral) {
        std::vector<BraidSectionLink> observed_links;
        std::vector<std::uint8_t> measured_lobes(evidence ? sections.size() : 0);
        std::vector<std::vector<int>> successors(sections.size());
        std::vector<unsigned char> tubular(sections.size()), lobed(sections.size());
        for (std::size_t i = 0; i < sections.size(); ++i) {
            const auto &sec = sections[i];
            const auto width = sec.bounds.max - sec.bounds.min;
            const float small = std::min(width.x, width.y), large = std::max(width.x, width.y);
            const float trace = sec.normal_xx + sec.normal_yy;
            const float determinant = sec.normal_xx * sec.normal_yy - sec.normal_xy * sec.normal_xy;
            const float winding = 2 * std::min(sec.plus, sec.minus);
            const auto from_head = sec.sum - s.cranial.head_center;
            // The mount lies behind the fringe. An enclosed face-framing
            // roll can have winding at both edges but remains a loose lock.
            tubular[i] = sec.count >= 4 && large < .88f * r && small > .18f * r && small > .54f * large &&
                from_head.x < .23f * r && std::abs(from_head.y) > .60f * r &&
                sec.alignment > .53f * sec.area && trace > .46f * sec.area && determinant > .155f * trace * trace;
            lobed[i] = tubular[i] && winding > .22f * sec.area;
        }
        for (std::size_t i = 0; i < n; ++i) {
            if (band[i] == absent || !tubular[band[i]])
                continue;
            const int u = band[i];
            for (int k = 0; k < 3; ++k) {
                const auto twin = s.topology.twin[3 * i + k];
                if (twin < 0)
                    continue;
                const int v = band[twin / 3];
                if (v != absent && tubular[v] && sections[v].station == sections[u].station + 1 &&
                    norm(sections[v].sum - sections[u].sum) < .23f * r) {
                    auto &edges = successors[u];
                    if (std::find(edges.begin(), edges.end(), v) == edges.end())
                        edges.push_back(v);
                }
            }
        }
        std::vector<Vec3f> toward_tip(sections.size()), toward_root(sections.size());
        for (std::size_t u = 0; u < sections.size(); ++u) {
            for (int v : successors[u]) {
                const auto step = unit(sections[v].sum - sections[u].sum);
                toward_tip[u] = toward_tip[u] + step;
                toward_root[v] = toward_root[v] + step;
            }
        }
        std::vector<float> radial_wall(sections.size());
        for (std::size_t i = 0; i < n; ++i) {
            if (band[i] == absent || !tubular[band[i]])
                continue;
            const auto id = band[i];
            const auto axis = unit(toward_tip[id] + toward_root[id]);
            const auto radial = unit(project(center(s.mesh, FaceId(i)) - sections[id].sum, axis));
            const auto wall = s.faces[i].normal;
            const auto weight = s.faces[i].twice_area;
            if (dot(wall, radial) > .50f)
                radial_wall[id] += weight;
        }
        for (std::size_t i = 0; i < sections.size(); ++i) {
            // The opposed helices must coincide with inward-facing lobe
            // seams. A smooth, closed curl follows the radial normal of its
            // own tilted axis and has no recurring lobe seams.
            const auto radial = radial_wall[i];
            const auto area = sections[i].area;
            lobed[i] = lobed[i] && radial > .25f * area && radial < .73f * area;
        }
        // The best run through each section has to carry repeated lobes;
        // this also admits the narrower neck between two supported lobes.
        std::vector<unsigned> order(sections.size());
        std::iota(order.begin(), order.end(), 0);
        std::sort(order.begin(), order.end(), [&](auto u, auto v) { return sections[u].station < sections[v].station; });
        std::vector<unsigned> rising(lobed.begin(), lobed.end()), falling = rising;
        for (auto u : order)
            for (auto v : successors[u])
                rising[v] = std::max(rising[v], rising[u] + lobed[v]);
        for (auto i = order.rbegin(); i != order.rend(); ++i)
            for (auto v : successors[*i])
                falling[*i] = std::max(falling[*i], falling[v] + lobed[*i]);
        const auto phase = [&](unsigned i) {
            return (sections[i].plus - sections[i].minus) / std::max(1e-20f, sections[i].area);
        };
        // When a braid is remeshed as one watertight cord, a section can
        // contain the entire weave. Look for opposed phases in paired cords
        // through several shared stations, even when the lobe cuts disappear.
        std::map<int, std::array<std::vector<unsigned>, 2>> paired;
        for (unsigned i : order) {
            const auto &sec = sections[i];
            const auto p = (sec.sum - s.cranial.head_center) * (1.f / r);
            const auto ext = (sec.bounds.max - sec.bounds.min) * (1.f / r);
            const float trace = sec.normal_xx + sec.normal_yy;
            const float det = sec.normal_xx * sec.normal_yy - sec.normal_xy * sec.normal_xy;
            const bool narrow = tubular[i] && rising[i] + falling[i] >= 4u + lobed[i];
            const bool fused = ext.x > .77f && ext.y > .75f && std::max(ext.x, ext.y) < 1.57f &&
                sec.area > .67f * r * r && sec.alignment > .47f * sec.area &&
                std::min(sec.plus, sec.minus) > .10f * sec.area && det > .220f * trace * trace;
            if ((narrow || fused) && p.z > -2.80f && p.z < .42f && p.x < -.32f && p.x > -1.45f &&
                std::abs(p.y) > .67f && std::abs(p.y) < 2.48f)
                paired[sec.station][p.y > 0.f].push_back(i);
        }
        struct Pair { int station; unsigned left, right; };
        std::vector<Pair> partners;
        for (const auto &[station, sides] : paired) {
            float best = INFINITY;
            Pair pick{};
            for (const auto left : sides[0])
                for (const auto right : sides[1]) {
                    const auto l = sections[left].sum - s.cranial.head_center;
                    const auto rgt = sections[right].sum - s.cranial.head_center;
                    const float dy = std::abs(l.y + rgt.y) / r;
                    const float dx = std::abs(l.x - rgt.x) / r;
                    const float ratio = sections[left].area / sections[right].area;
                    if (dy > .49f || dx > .45f || ratio < .39f || ratio > 2.55f)
                        continue;
                    const float score = dx + dy + .24f * std::abs(std::log(ratio));
                    if (score < best) {
                        best = score;
                        pick = {station, left, right};
                    }
                }
            if (std::isfinite(best))
                partners.push_back(pick);
        }
        for (auto start = partners.begin(); start != partners.end();) {
            auto end = start + 1;
            while (end != partners.end() && end->station - (end - 1)->station <= 2 &&
                   norm(sections[end->left].sum - sections[(end - 1)->left].sum) < .34f * r &&
                   norm(sections[end->right].sum - sections[(end - 1)->right].sum) < .34f * r)
                ++end;
            unsigned opposed = 0;
            bool positive = false, negative = false;
            for (auto p = start; p != end; ++p) {
                const float l = phase(p->left), rgt = phase(p->right);
                if (l * rgt < -.0028f) {
                    ++opposed;
                    positive |= l > .05f;
                    negative |= l < -.05f;
                }
            }
            if (end - start >= 5 && opposed >= 3 && positive && negative) {
                for (auto p = start; p != end; ++p) {
                    braid[p->left] = braid[p->right] = true;
                    if (evidence)
                        observed_links.push_back({std::uint32_t(p->left), std::uint32_t(p->right),
                                                  BraidSectionLinkKind::counter_winding_pair});
                }
            }
            start = end;
        }

        // On a single rear plait, the three lanes join at successive
        // expanded sections and split at the narrow necks. Run along the
        // widest connected lumen and count these repeated area peaks.
        // Non-bun radial chains supplement continuous tracking only. They
        // are not counter-winding graph witnesses, nor new card feature IDs.
        std::vector<unsigned char> extended;
        if (flow.has_updo_bun || plaits) {
            std::map<int, std::vector<unsigned>> rear_sections;
            for (const auto id : order) {
                const auto p = sections[id].sum - s.cranial.head_center;
                if (tubular[id] && (flow.has_updo_bun ? p.x < -.65f * r : p.z < 0.f) && p.z < .37f * r)
                    rear_sections[sections[id].station].push_back(id);
            }
            std::vector<unsigned char> matched(sections.size());
            for (const auto begin : order) {
                const auto rel = sections[begin].sum - s.cranial.head_center;
                if (!tubular[begin] || matched[begin] || (flow.has_updo_bun && rel.x > -.65f * r) || rel.z > -.39f * r)
                    continue;
                std::vector<unsigned> chain{begin};
                for (;;) {
                    const auto u = chain.back();
                    const auto next = rear_sections.find(sections[u].station + 1);
                    if (next == rear_sections.end())
                        break;
                    auto best = sections.size();
                    float score = -INFINITY;
                    for (const auto v : next->second) {
                        const auto shift = sections[v].sum - sections[u].sum;
                        if (std::abs(shift.x) > .10f * r || std::abs(shift.y) > .155f * r)
                            continue;
                        const auto value = sections[v].area / (r * r) - .90f * std::hypot(shift.x, shift.y) / r;
                        if (value > score) {
                            best = v;
                            score = value;
                        }
                    }
                    if (best == sections.size())
                        break;
                    chain.push_back(unsigned(best));
                }
                if (chain.size() < 10)
                    continue;
                unsigned bulges = 0;
                std::vector<unsigned> peaks;
                for (std::size_t i = 1; i + 1 < chain.size(); ++i) {
                    const auto u = chain[i];
                    const auto before = sections[chain[i - 1]].area, after = sections[chain[i + 1]].area;
                    if (sections[u].area > 1.075f * std::max(before, after) &&
                        sections[u].area > 1.22f * std::min(before, after) && radial_wall[u] < .93f * sections[u].area) {
                        ++bulges;
                        if (evidence)
                            peaks.push_back(u);
                    }
                }
                // Without a measured bun, require independent inward seams
                // and opposing helices, not just the bulges of a loose curl.
                if (!flow.has_updo_bun && std::ranges::count_if(chain, [&](auto u) { return lobed[u]; }) < 4)
                    continue;
                if (bulges >= 3) {
                    if (evidence && !flow.has_updo_bun && extended.empty())
                        extended = braid;
                    auto &mask = extended.empty() ? braid : extended;
                    for (const auto u : chain)
                        mask[u] = matched[u] = true;
                    if (evidence && flow.has_updo_bun) {
                        for (auto u : peaks)
                            measured_lobes[u] |= braid_radial_peak;
                        for (std::size_t i = 1; i < chain.size(); ++i)
                            observed_links.push_back({chain[i], chain[i - 1], BraidSectionLinkKind::aligned_axis});
                    }
                }
            }
        }

        const bool detected = std::ranges::any_of(braid, [](auto found) { return found != 0; });
        if (plaits && (detected || !extended.empty()))
            track_plaits(s, sections, order, extended.empty() ? braid : extended, band, r, *plaits);
        if (detected && evidence) {
            // Canonical Z bands represent descending plaits. Keep equal-band
            // nodes ordered by first native face, independent of thread count.
            std::vector<std::uint32_t> selected;
            for (std::uint32_t u = 0; u < sections.size(); ++u) {
                if (!braid[u])
                    continue;
                selected.push_back(u);
                for (auto v : successors[u])
                    if (braid[v])
                        observed_links.push_back({std::uint32_t(v), u, BraidSectionLinkKind::manifold_axis});
            }
            std::sort(selected.begin(), selected.end(), [&](auto u, auto v) {
                return std::pair{-sections[u].station, sections[u].anchor} <
                       std::pair{-sections[v].station, sections[v].anchor};
            });
            std::vector<std::int32_t> remap(sections.size(), invalid_id);
            for (auto u : selected) {
                const auto &sec = sections[u];
                remap[u] = std::int32_t(evidence->sections.size());
                if (lobed[u])
                    measured_lobes[u] |= braid_counter_winding;
                evidence->sections.push_back({sec.sum, sec.bounds, sec.anchor, sec.station, measured_lobes[u]});
            }
            for (auto link : observed_links) {
                link.from = std::uint32_t(remap[link.from]);
                link.to = std::uint32_t(remap[link.to]);
                evidence->links.push_back(link);
            }
            const auto edge_key = [](const BraidSectionLink &link) {
                return std::tuple{link.from, link.to, link.kind};
            };
            auto &links = evidence->links;
            std::ranges::sort(links, {}, edge_key);
            const auto duplicates = std::ranges::unique(links, {}, edge_key);
            links.erase(duplicates.begin(), duplicates.end());
            evidence->section_by_face.resize(n, invalid_id);
            for (std::size_t i = 0; i < n; ++i)
                if (band[i] != absent)
                    evidence->section_by_face[i] = remap[band[i]];
        }
    }
    parallel(n, threads, [&](std::size_t i) {
        if (band[i] == absent || kind[i] == FeatureKind::ahoge || kind[i] == FeatureKind::updo_coil ||
            (lateral && kind[i] == FeatureKind::braid_lobe))
            return;
        const auto &sec = sections[band[i]];
        if (sec.count < 4 || sec.area <= 0)
            return;
        const Vec3f width = sec.bounds.max - sec.bounds.min;
        float small = std::min(width.x, lateral ? width.z : width.y),
              large = std::max(width.x, lateral ? width.z : width.y);
        if (large < .26f * r && small < .15f * r &&
            (lateral || std::abs(sec.sum.y) > .6f * r || sec.sum.z < -.75f * r)) {
            if (sec.alignment > .37f * sec.area)
                kind[i] = FeatureKind::thin_wisp;
            return;
        }
        if (braid[band[i]]) {
            kind[i] = FeatureKind::braid_lobe;
        } else if (!lateral && large <= 1.45f * r && small >= .18f * r && small >= .32f * large &&
                   (std::abs(sec.sum.y) >= .66f * r || sec.sum.z <= -.85f * r)) {
            const float winding = std::abs(sec.plus - sec.minus) / sec.area;
            const float alternating = 2 * std::min(sec.plus, sec.minus) / sec.area;
            if (winding > .38f && winding > alternating)
                kind[i] = FeatureKind::drill;
        }
    });
}
// A relief braid can be a chain of separate, tapered solids. A world-space
// slice sees only isolated wisps here. Measure each solid in its own frame,
// then look for the repeated skew contacts of the two banks of a chevron.
void classify_relief_plaits(const SourceAnalysis &s, const std::vector<Piece> &pieces,
                            FlowAndFeatures &out, std::vector<FeatureKind> &kind) {
    struct Lobe {
        ComponentId component;
        Vec3f centroid, axis;
        float width, span;
        std::vector<int> neighbors;
    };
    const float r = s.cranial.skull_radius;
    constexpr int min_lobes = 5;
    if (pieces.size() < min_lobes)
        return;
    std::vector<std::vector<FaceId>> faces(pieces.size());
    for (FaceId i = 0; i < FaceId(s.faces.size()); ++i) {
        const auto &face = s.faces[i];
        if (face.classification != FaceClass::exterior)
            continue;
        const auto &piece = pieces[face.component];
        if (piece.area >= .05 * r * r && piece.area <= 3.5 * r * r)
            faces[face.component].push_back(i);
    }
    std::vector<Lobe> lobes;
    for (ComponentId id = 0; id < ComponentId(pieces.size()); ++id) {
        const auto &patch = faces[id];
        if (patch.size() < 24)
            continue;
        const float mass = float(pieces[id].area);
        Vec3f mean{};
        float tracked = 0.f;
        bool reserved = false;
        for (auto i : patch) {
            mean = mean + center(s.mesh, i) * s.faces[i].twice_area;
            if (!out.plait_by_face.empty() && out.plait_by_face[i] >= 0)
                tracked += s.faces[i].twice_area;
            reserved |= kind[i] == FeatureKind::braid_lobe || raised_region(s, out, i) >= 0;
        }
        mean = mean * (1.f / mass);
        const auto radial = mean - s.cranial.head_center;
        if (reserved || tracked > .55f * mass || norm(radial) > 1.65f * r || norm(radial) < .75f * r)
            continue;
        // Area covariance, not the longest AABB dimension or the tessellation
        // density. Start power iteration at an observed extremum of the patch.
        Vec3f axis{}, row_x{}, row_y{}, row_z{};
        for (auto i : patch) {
            const auto d = center(s.mesh, i) - mean;
            const auto w = d * (s.faces[i].twice_area / mass);
            row_x = row_x + w * d.x;
            row_y = row_y + w * d.y;
            row_z = row_z + w * d.z;
            if (dot(d, d) > dot(axis, axis))
                axis = d;
        }
        for (int k = 0; k < 6; ++k)
            axis = unit(row_x * axis.x + row_y * axis.y + row_z * axis.z);
        if (norm(axis) < .5f || std::abs(dot(axis, unit(radial))) > .60f)
            continue;
        const auto u = unit(cross(radial, axis)), v = cross(axis, u);
        float lo = 0.f, hi = 0.f, uu = 0.f, uv = 0.f, vv = 0.f, spread = 0.f;
        for (auto i : patch) {
            const auto &face = s.faces[i];
            const auto d = project(center(s.mesh, i) - mean, axis);
            const float x = dot(face.normal, u), y = dot(face.normal, v), w = face.twice_area / mass;
            spread += dot(d, d) * w;
            uu += x * x * w;
            uv += x * y * w;
            vv += y * y * w;
            for (auto vertex : s.mesh.triangles[i]) {
                const float along = dot(s.mesh.vertices[vertex] - mean, axis);
                lo = std::min(lo, along);
                hi = std::max(hi, along);
            }
        }
        // Require two substantial transverse normal directions. A bent card,
        // or a thin decorative line crossing a lock, is not a plump lobe.
        const float width = 2.f * std::sqrt(spread), span = hi - lo;
        if (uu + vv < .80f || uu + vv - std::hypot(uu - vv, 2.f * uv) < .50f ||
            width < .06f * r || width > .35f * r || span < 2.f * width || span > 8.f * width || span > 1.4f * r)
            continue;
        lobes.push_back({id, mean, axis, width, span, {}});
    }
    if (lobes.size() < min_lobes)
        return;
    Islands chains(lobes.size());
    for (int i = 0; i < int(lobes.size()); ++i) {
        auto &a = lobes[i];
        for (int j = 0; j < i; ++j) {
            auto &b = lobes[j];
            const float width = std::min(a.width, b.width);
            if (std::max(a.width, b.width) > 1.85f * width || std::abs(dot(a.axis, b.axis)) < .42f ||
                norm(a.centroid - b.centroid) > .65f * (a.span + b.span))
                continue;
            const SurfaceFilter other{{}, -1.f, b.component};
            if (!std::ranges::any_of(faces[a.component], [&](FaceId face) {
                    return has_exterior_within(s, center(s.mesh, face), .22f * width, other);
                }))
                continue;
            a.neighbors.push_back(j);
            b.neighbors.push_back(i);
            chains.join(i, j);
        }
    }
    // At a weave junction the same lobe meets two successive, roughly
    // parallel lobes of the other bank. Neither a fan nor one crossing suffices.
    std::vector<int> junctions(lobes.size()), start(lobes.size(), -1);
    const auto crown = [&](int i) { return norm(lobes[i].centroid - s.cranial.crown_center); };
    for (int i = 0; i < int(lobes.size()); ++i) {
        const auto &lobe = lobes[i];
        const int group = chains.root(i);
        if (start[group] < 0 || crown(i) < crown(start[group]))
            start[group] = i;
        const auto station = [&](int j) { return dot(lobes[j].centroid - lobe.centroid, lobe.axis); };
        const auto skew = [&](int j) { return std::abs(dot(lobe.axis, lobes[j].axis)) < .91f; };
        junctions[group] += std::ranges::any_of(lobe.neighbors, [&](int j) {
            if (!skew(j) || station(j) >= 0.f)
                return false;
            return std::ranges::any_of(lobe.neighbors, [&](int k) {
                return skew(k) && station(k) > 0.f && station(k) - station(j) > lobe.width &&
                       std::abs(dot(lobes[j].axis, lobes[k].axis)) > .90f;
            });
        });
    }
    for (int group = 0; group < int(lobes.size()); ++group) {
        if (junctions[group] < 3 || chains.parent[group] > -min_lobes)
            continue;
        if (out.plait_by_face.empty())
            out.plait_by_face.assign(s.faces.size(), invalid_id);
        out.relief_axes.resize(pieces.size());
        const auto &first = lobes[start[group]];
        const auto anchor = faces[first.component].front();
        Vec3f forward{};
        for (int j : first.neighbors)
            forward = forward + (lobes[j].centroid - first.centroid);
        // Propagate polarity along the arc, even where it levels or turns up.
        std::vector<int> pending;
        const auto orient = [&](int i, Vec3f heading) {
            const auto &lobe = lobes[i];
            auto &axis = out.relief_axes[lobe.component];
            if (norm(axis) > .5f)
                return;
            axis = dot(lobe.axis, heading) < 0.f ? lobe.axis * -1.f : lobe.axis;
            pending.push_back(i);
            for (auto face : faces[lobe.component]) {
                kind[face] = FeatureKind::braid_lobe;
                out.plait_by_face[face] = anchor;
            }
        };
        orient(start[group], forward);
        for (std::size_t k = 0; k < pending.size(); ++k) {
            const auto &lobe = lobes[pending[k]];
            for (auto j : lobe.neighbors)
                orient(j, out.relief_axes[lobe.component]);
        }
    }
}

struct RegionSamples {
    FaceId top{-1}, bottom{-1};
    float high{}, low{};
};
struct SegmentResult {
    std::vector<int> island;
    std::vector<RegionSamples> region;
    int island_count{};
};
SegmentResult segment(const SourceAnalysis &s, const SolveOptions &options, FlowAndFeatures &out,
                      const std::vector<Piece> &pieces) {
    const auto count = s.faces.size();
    std::vector<FeatureKind> kind(count), smooth(count);
    parallel(count, options.thread_count, [&](std::size_t i) {
        const auto &f = s.faces[i];
        if (f.classification == FaceClass::exterior)
            kind[i] = classify_feature(center(s.mesh, static_cast<int>(i)), f.normal, out.flow[i],
                                       pieces[f.component], s, out);
    });
    classify_branches(s, out, options.thread_count, false, kind, out.retain_braid_graph ? &out.braids : nullptr,
                      &out.plait_by_face);
    classify_branches(s, out, options.thread_count, true, kind, nullptr);
    classify_relief_plaits(s, pieces, out, kind);
    parallel(count, options.thread_count, [&](std::size_t i) {
        auto pick = kind[i];
        std::array<FeatureKind, 3> nb{pick, pick, pick};
        for (int k = 0; k < 3; ++k)
            if (!(out.flow[i].cut_edges & (1u << k)))
                nb[k] = kind[s.topology.twin[3 * i + k] / 3];
        if (nb[0] == nb[1] && nb[1] == nb[2])
            pick = nb[0];
        smooth[i] = pick;
    });
    kind.swap(smooth);
    Islands islands(count), regions(count);
    for (int i = 0; i < static_cast<int>(count); ++i)
        for (int k = 0; k < 3; ++k)
            if (!(out.flow[i].cut_edges & (1u << k))) {
                auto g = s.topology.twin[3 * i + k] / 3;
                if (g > i) {
                    islands.join(i, g);
                    if (kind[i] == kind[g])
                        regions.join(i, g);
                }
            }
    SegmentResult result;
    result.island.assign(count, -1);
    out.feature_by_face.assign(count, -1);
    std::vector<int> island_id(count, -1), region_id(count, -1);
    for (int i = 0; i < static_cast<int>(count); ++i) {
        const auto &f = s.faces[i];
        if (f.classification != FaceClass::exterior)
            continue;
        int &island = island_id[islands.root(i)];
        if (island < 0)
            island = result.island_count++;
        result.island[i] = island;
        int &label = region_id[regions.root(i)];
        if (label < 0) {
            label = static_cast<int>(out.features.size());
            FeatureRegion region;
            region.component = f.component;
            region.representative = i;
            region.kind = kind[i];
            region.bounds = empty_bounds();
            out.features.push_back(region);
            result.region.emplace_back();
        }
        out.feature_by_face[i] = label;
        auto &region = out.features[label];
        for (auto v : s.mesh.triangles[i])
            expand(region.bounds, s.mesh.vertices[v]);
        auto &samples = result.region[label];
        auto p = center(s.mesh, i);
        float z = p.z;
        if (samples.top < 0 || z > samples.high) {
            samples.top = i;
            samples.high = z;
        }
        if (samples.bottom < 0 || z < samples.low) {
            samples.bottom = i;
            samples.low = z;
        }
        if (f.twice_area > s.faces[region.representative].twice_area)
            region.representative = i;
    }
    return result;
}
using Cell = std::array<int, 3>;
struct CellHash {
    std::size_t operator()(const Cell &c) const noexcept {
        std::uint64_t h = 1469598103934665603ull;
        for (int x : c) {
            h ^= static_cast<unsigned>(x);
            h *= 1099511628211ull;
        }
        return static_cast<std::size_t>(h);
    }
};
Cell cell(Vec3f p, float width) {
    return {static_cast<int>(std::floor(p.x / width)), static_cast<int>(std::floor(p.y / width)),
            static_cast<int>(std::floor(p.z / width))};
}
void emit_seeds(const SourceAnalysis &s, const SegmentResult &seg, FlowAndFeatures &out,
                std::vector<bool> &rooted) {
    const auto r = s.cranial.skull_radius;
    std::vector<FaceId> optimal(rooted.size(), -1);
    std::vector<float> cost(rooted.size(), 1e30f);
    std::map<std::pair<int, Cell>, FaceId> patches;
    for (FaceId f = 0; f < static_cast<FaceId>(s.faces.size()); ++f)
        if (seg.island[f] >= 0) {
            auto p = center(s.mesh, f);
            const auto n = s.faces[f].normal;
            if (p.z < .47f * r || std::hypot(p.x, p.y) > 1.30f * r || n.z < .22f ||
                out.features[out.feature_by_face[f]].kind == FeatureKind::ahoge)
                continue;
            const auto &part = s.parting;
            float side = part.mode == MTG_PART_WHORL
                             ? std::hypot(p.x - part.whorl_center.x, p.y - part.whorl_center.y)
                             : std::abs(part.distance(p));
            int island = seg.island[f];
            float score = side + .22f * norm(p - s.cranial.crown_center) - .11f * r * n.z;
            if (score < cost[island]) {
                cost[island] = score;
                optimal[island] = f;
            }
            if (side > .23f * r || p.z > 1.65f * r)
                continue;
            auto key = std::pair{island, cell(p, .16f * r)};
            auto [it, inserted] = patches.try_emplace(key, f);
            if (!inserted && s.faces[it->second].normal.z < n.z)
                it->second = f;
        }
    // Ties at the temple can begin below the upper crown. Compare against the
    // actual UV scalp at the closest proximal sample for each unseeded island.
    std::vector<FaceId> lateral_root(rooted.size(), -1);
    std::vector<float> lateral_distance(rooted.size(), std::numeric_limits<float>::infinity());
    auto anchor_distance = [&](FaceId f, float max_distance) {
        const auto &part = s.faces[f];
        const auto p = center(s.mesh, f);
        if (p.z < -.42f * r || std::hypot(p.x, p.y) > 1.48f * r ||
            dot(part.normal, unit(p - s.cranial.head_center)) < .22f)
            return std::numeric_limits<float>::infinity();
        const float reach = s.scalp.is_explicit ? std::max(max_distance, authored_roof_reach * r) : max_distance;
        auto pin = flow_scalp_pin(s, p, part.normal, reach);
        if (!pin)
            return std::numeric_limits<float>::infinity();
        auto base = scalp_pin_position(s.scalp, *pin);
        float d = norm(p - base);
        if (d <= max_distance && scalp_approach_supported(s, base, p))
            return d;
        if (s.scalp.is_explicit && authored_root_entry_supported(s, *pin, {p, part.normal, {f, centroid_weights}}))
            return d;
        return std::numeric_limits<float>::infinity();
    };
    // Use the ellipsoid only to shortlist candidates. Exact scalp and barrier
    // queries are reserved for the best candidates below.
    for (const auto &sample : s.exterior_cloud.samples) {
        int f = sample.ref.face, i = seg.island[f];
        auto p = sample.position;
        if (i < 0 || p.z < -.42f * r || p.z > .8f * r || dot(sample.normal, unit(p)) < .22f)
            continue;
        const auto radii = s.cranial.head_radii;
        auto q = Vec3f{p.x / radii.x, p.y / radii.y, p.z / radii.z};
        float estimate = std::abs(norm(q) - 1);
        if (estimate < lateral_distance[i]) {
            lateral_distance[i] = estimate;
            lateral_root[i] = f;
        }
    }
    std::vector<std::uint8_t> crown(s.faces.size());
    auto emit = [&](FaceId f, SeedKind kind) { out.seeds.push_back({{f, centroid_weights}, kind, {}}); };
    for (const auto &[key, f] : patches) {
        if (!std::isfinite(anchor_distance(f, .48f * r)))
            continue;
        if (!crown[f])
            emit(f, SeedKind::crown);
        crown[f] = 1;
        rooted[key.first] = true;
    }
    for (std::size_t i = 0; i < optimal.size(); ++i)
        if (!rooted[i]) {
            for (auto f : {optimal[i], lateral_root[i]})
                if (f >= 0 && std::isfinite(anchor_distance(f, .45f * r))) {
                    emit(f, SeedKind::crown);
                    rooted[i] = true;
                    break;
                }
        }
    for (std::size_t i = 0; i < out.features.size(); ++i) {
        const auto &region = out.features[i];
        emit(region.representative, SeedKind::feature);
        emit(seg.region[i].bottom, region.kind == FeatureKind::bang ? SeedKind::lip : SeedKind::tip);
    }
    for (const auto knot : s.bang_rim.knots) {
        auto hit = nearest_exterior(s, {knot.x, knot.y, knot.z}, .08f * r);
        if (hit)
            out.seeds.push_back({hit->ref, SeedKind::lip, {}});
    }
}
struct Contact {
    SurfaceRef ref;
    Vec3f p;
    int island;
};
struct JoinCandidate {
    int a{}, b{};
    Contact left{}, right{};
    float cost{};
};
bool seam_endpoint(const SourceAnalysis &s, FaceId f) {
    for (int k = 0; k < 3; ++k)
        if (s.topology.twin[3 * f + k] < 0)
            return true;
    return false;
}
void link_islands(const SourceAnalysis &s, const SegmentResult &seg, FlowAndFeatures &out,
                  const std::vector<bool> &rooted) {
    if (seg.island_count < 2 || std::all_of(rooted.begin(), rooted.end(), [](bool value) { return value; }))
        return;
    const float r = s.cranial.skull_radius;
    // Contact candidates come from the two observed surfaces. Quantization only
    // schedules the search; distances, normals and clearance use the original triangles.
    const float reach = std::min(.16f * r, std::max(.048f * r, s.frame.canonical_mm(8)));
    const float width = reach * .6f;
    std::unordered_map<Cell, std::vector<Contact>, CellHash> grid;
    auto remember = [&](SurfaceRef ref, Vec3f p) {
        auto key = cell(p, width);
        auto &bucket = grid[key];
        int island = seg.island[ref.face];
        auto old = std::find_if(bucket.begin(), bucket.end(),
                                [&](const Contact &other) { return other.island == island; });
        if (old == bucket.end()) {
            bucket.push_back({ref, p, island});
            return;
        }
        Vec3f middle{(static_cast<float>(key[0]) + .5f) * width, (static_cast<float>(key[1]) + .5f) * width,
                     (static_cast<float>(key[2]) + .5f) * width};
        auto v = p - middle, u = old->p - middle;
        if (std::pair{dot(v, v), ref.face} < std::pair{dot(u, u), old->ref.face})
            *old = {ref, p, island};
    };
    for (const auto &sample : s.exterior_cloud.samples)
        remember(sample.ref, sample.position);
    for (const auto &region : seg.region)
        remember({region.top, centroid_weights}, center(s.mesh, region.top));
    // Retain alternatives: the closest pair may be on opposite sides of a socket.
    std::map<std::pair<int, int>, std::vector<JoinCandidate>> by_pair;
    for (const auto &[key, bucket] : grid)
        for (auto a : bucket) {
            if (rooted[a.island])
                continue;
            for (int dx = -2; dx <= 2; ++dx)
                for (int dy = -2; dy <= 2; ++dy)
                    for (int dz = -2; dz <= 2; ++dz) {
                        auto it = grid.find({key[0] + dx, key[1] + dy, key[2] + dz});
                        if (it == grid.end())
                            continue;
                        for (const auto &b : it->second) {
                            auto fa = a.ref.face, fb = b.ref.face;
                            if (a.island == b.island || (!rooted[b.island] && a.island > b.island))
                                continue;
                            // Across a cut in one native component, require an open seam
                            // on both independent patches. A true twin remains a barrier.
                            bool seam = s.faces[fa].component == s.faces[fb].component;
                            if (seam && (!seam_endpoint(s, fa) || !seam_endpoint(s, fb)))
                                continue;
                            bool across_twin = false;
                            for (int k = 0; k < 3; ++k) {
                                int twin = s.topology.twin[3 * fa + k];
                                if (twin >= 0 && twin / 3 == fb)
                                    across_twin = true;
                            }
                            if (across_twin)
                                continue;
                            float distance = norm(a.p - b.p);
                            if (distance > reach || (!out.has_updo_bun && crosses_part(s, a.p, b.p)))
                                continue;
                            auto ta = out.flow[fa].tangent_axis, tb = out.flow[fb].tangent_axis;
                            float alignment = std::abs(dot(ta, tb));
                            if (alignment < .52f)
                                continue;
                            float facing = dot(s.faces[fa].normal, s.faces[fb].normal);
                            if (facing < .05f && distance > .026f * r)
                                continue;
                            const auto direction = unit(a.p - b.p);
                            if (seam && (facing < .70f || alignment < .78f || distance > .055f * r ||
                                         std::abs(dot(direction, s.faces[fa].normal)) > .26f ||
                                         std::abs(dot(direction, s.faces[fb].normal)) > .26f))
                                continue;
                            if (distance > .065f * r &&
                                std::min(std::abs(dot(ta, direction)), std::abs(dot(tb, direction))) < .50f)
                                continue;
                            // Restrict longer joins to the proximal attachment of the unrooted part.
                            const auto &feature = out.features[out.feature_by_face[fa]];
                            if (distance > .045f * r && a.p.z < feature.bounds.max.z - .32f * r)
                                continue;
                            float cost = std::max(.00001f * r, distance) *
                                         (1.35f - .35f * alignment + .20f * std::max(0.f, -facing));
                            const int lo = std::min(a.island, b.island), hi = std::max(a.island, b.island);
                            auto &choices = by_pair[{lo, hi}];
                            JoinCandidate candidate{lo, hi, a, b, cost};
                            auto cmp = [](const JoinCandidate &x, const JoinCandidate &y) {
                                return std::tie(x.cost, x.left.ref.face, x.right.ref.face) <
                                       std::tie(y.cost, y.left.ref.face, y.right.ref.face);
                            };
                            auto where = std::lower_bound(choices.begin(), choices.end(), candidate, cmp);
                            if (choices.size() < 6 || where != choices.end()) {
                                choices.insert(where, candidate);
                                if (choices.size() > 6)
                                    choices.pop_back();
                            }
                        }
                    }
        }
    std::vector<JoinCandidate> feasible;
    for (const auto &[pair, choices] : by_pair) {
        (void)pair;
        for (const auto &candidate : choices) {
            const auto &a = candidate.left;
            const auto &b = candidate.right;
            if (crosses_cavity(s, a.p, b.p))
                continue;
            const auto &af = s.faces[a.ref.face];
            const auto &bf = s.faces[b.ref.face];
            bool pass = true;
            for (float u : {.2f, .5f, .8f}) {
                auto p = a.p + (b.p - a.p) * u;
                if (solid_gap(s, p) < -.025f * r) {
                    pass = false;
                    break;
                }
                const float tolerance = .045f * r;
                if (!nearest_exterior(s, p, tolerance, SurfaceFilter{af.normal, .30f, af.component}) &&
                    !nearest_exterior(s, p, tolerance, SurfaceFilter{bf.normal, .30f, bf.component})) {
                    pass = false;
                    break;
                }
            }
            if (pass) {
                feasible.push_back(candidate);
                break;
            }
        }
    }
    std::sort(feasible.begin(), feasible.end(), [](const JoinCandidate &a, const JoinCandidate &b) {
        return std::tie(a.cost, a.a, a.b) < std::tie(b.cost, b.a, b.b);
    });
    Islands connected(rooted.size() + 1);
    const int scalp = static_cast<int>(rooted.size());
    for (int i = 0; i < scalp; ++i)
        if (rooted[i])
            connected.join(i, scalp);
    for (const auto &link : feasible)
        if (connected.root(link.a) != connected.root(link.b)) {
            connected.join(link.a, link.b);
            out.links.push_back({link.left.ref, link.right.ref, link.cost});
        }
}
} // namespace

ExteriorLaneLimits exterior_lane_limits(const SourceAnalysis &a) {
    const auto &scalp = a.scalp.bvh.nodes.front().bounds;
    const float r = a.cranial.skull_radius;
    // Raising the visible roof does not raise the lower boundary of the
    // cranial band. Keep the latter tied to the core head fit.
    const float upper = a.cranial.head_center.z + a.cranial.head_radii.z - .68f * r;
    return {std::max(scalp.min.z, upper), .030f * r, .17f * r};
}

bool allows_ascending_tip(const SourceAnalysis &a, const FlowAndFeatures &f, FeatureId id, Vec3f midpoint) {
    if (id < 0)
        return false;
    const auto type = f.features[id].kind;
    if (type == FeatureKind::ahoge || type == FeatureKind::updo_coil)
        return true;
    if (!f.has_updo_bun || (type != FeatureKind::sheet && type != FeatureKind::posterior))
        return false;
    const auto q = midpoint - a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    // A displaced tie pulls the opposite bank over the crown. Do not
    // extend that launch down the far fringe and back up the same track.
    const bool far_bank = q.y * (f.updo_gather.y - a.cranial.head_center.y) < 0.f && std::abs(q.y) > .42f * r;
    return f.gather_domain(q, r) && (!far_bank || q.x < .24f * r) && q.z > -1.09f * r && norm(q) < 1.76f * r;
}

namespace {
template <class Height>
ExteriorLaneRange select_exterior_lane(const ExteriorLaneLimits &limits, std::size_t n, Height height,
                                       bool fixed_launch) {
    if (n < 2)
        return {0, n, false};
    // The unsigned texture/geodesic field can follow a ridge in either direction.
    // A cap end is proximal even when the field's distance says otherwise.
    const bool reverse = !fixed_launch && height(n - 1) >= limits.upper_scalp_z &&
                         height(n - 1) > height(0) + limits.order_tolerance;
    auto z = [&](std::size_t i) { return height(reverse ? n - 1 - i : i); };
    std::size_t start = 0, end = n - 1;
    if (!fixed_launch) {
        // A trace can enter and leave the cap with both ends low. Start at
        // its proximal crest and keep the distal arm in the authored flow.
        // Once the lane has made a real descent, a later crest is a return.
        std::size_t crest = 0;
        for (std::size_t i = 1; i + 1 < n; ++i) {
            if (z(crest) >= limits.upper_scalp_z && z(crest) - z(i) > limits.min_return_rise)
                break;
            if (z(i) > z(crest))
                crest = i;
        }
        if (z(crest) >= limits.upper_scalp_z && z(crest) > z(0) + 2.f * limits.order_tolerance)
            start = crest;
    }
    // Once a lock has dipped, keep a low J or spiral. A substantial return
    // into the skull band is another arm and ends at its distal minimum.
    auto low = start;
    for (auto i = start + 1; i < n; ++i) {
        if (z(i) <= z(low))
            low = i;
        else if (low > start && z(i) >= limits.upper_scalp_z && z(i) - z(low) > limits.min_return_rise) {
            end = low;
            break;
        }
    }
    return {reverse ? n - 1 - end : start, end - start + 1, reverse};
}
} // namespace

ExteriorLaneRange exterior_lane_range(const ExteriorLaneLimits &limits, std::span<const PathSample> path) {
    return select_exterior_lane(limits, path.size(), [&](auto i) { return path[i].position.z; }, false);
}

ExteriorLaneRange exterior_lane_range(const ExteriorLaneLimits &limits, std::span<const DraftPoint> path,
                                      bool fixed_launch) {
    return select_exterior_lane(limits, path.size(), [&](auto i) { return path[i].sample.position.z; }, fixed_launch);
}

FlowAndFeatures build_flow_and_features(const MeshView &input, const SourceAnalysis &analysis,
                                        const SolveOptions &options, MtgSolveStats &stats, bool retain_braid_graph,
                                        const MtgNeuralFlowPriorV1 *prior) {
    FlowAndFeatures out;
    out.retain_braid_graph = retain_braid_graph;
    detect_updo_bun(analysis, out);
    initialize_flow(analysis, input, options, out, prior);
    const auto pieces = describe_pieces(analysis, out);
    find_raised_stems(analysis, pieces, out);
    find_connected_crests(analysis, out);
    auto segmentation = segment(analysis, options, out, pieces);
    detect_tail_ties(analysis, out);
    std::vector<bool> rooted(static_cast<std::size_t>(segmentation.island_count));
    emit_seeds(analysis, segmentation, out, rooted);
    link_islands(analysis, segmentation, out, rooted);
    for (auto face : out.raised_stems)
        if (face >= 0)
            out.seeds.push_back({{face, centroid_weights}, SeedKind::crown, {}});
    stats.feature_count = static_cast<unsigned>(out.features.size());
    return out;
}
} // namespace mtg
