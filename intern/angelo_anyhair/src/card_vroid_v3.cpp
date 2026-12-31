#include "card_vroid_v3.hpp"

#if defined(MTG_BUILD_CARDS_V2)
#include "structural_evidence.hpp"
#include <numbers>

namespace mtg {
using namespace structural_math;

// A blunt cut needs a repeated horizontal *edge*, not just tip vertices
// scattered at similar heights. Count supported intervals within rim runs;
// a tiny grooming gap is fine, but a pointed lobe contributes no flat length.
std::optional<FlatFringe> detect_source_flat_fringe(const SourceAnalysis &src) {
    const float r = src.cranial.skull_radius, cy = src.cranial.head_center.y;
    struct Edge { RimKnot a, b; };
    std::vector<Edge> level;
    for (const auto run : src.bang_rim.runs) {
        for (std::uint32_t i = run.first + 1; i < run.first + run.count; ++i) {
            const auto &a = src.bang_rim.knots[i - 1], &b = src.bang_rim.knots[i];
            if (a.y < cy - .57f * r || b.y > cy + .57f * r) continue;
            if (b.y - a.y > .032f * r || std::abs(b.z - a.z) > .12f * (b.y - a.y)) continue;
            level.push_back({a, b});
        }
    }
    FlatFringe best{};
    float support = 0.f;
    for (const auto seed : level) {
        float left = 0.f, right = 0.f, length_sum = 0.f, height = 0.f;
        const auto commit = [&] {
            if (length_sum > support && length_sum > .36f * r && right - left > .70f * r &&
                length_sum > .46f * (right - left) && left < cy - .23f * r && right > cy + .23f * r) {
                best = {height / length_sum, left, right};
                support = length_sum;
            }
        };
        for (const auto &edge : level) {
            if (std::abs(edge.a.z - seed.a.z) > .014f * r || std::abs(edge.b.z - seed.a.z) > .014f * r) continue;
            if (length_sum > 0.f && edge.a.y - right > .24f * r) {
                commit();
                length_sum = height = 0.f;
            }
            if (length_sum == 0.f) left = edge.a.y;
            right = edge.b.y;
            const float dy = edge.b.y - edge.a.y;
            height += dy * .5f * (edge.a.z + edge.b.z);
            length_sum += dy;
        }
        commit();
    }
    return support > 0.f ? std::optional{best} : std::nullopt;
}

namespace {
constexpr int peel_count = 16;
constexpr int roof_samples = 24;
constexpr int hem_samples = 56;
constexpr float tau = 2.f * std::numbers::pi_v<float>;

float smooth(float u) {
    u = std::clamp(u, 0.f, 1.f);
    return u * u * (3.f - 2.f * u);
}

struct PeelSample { Vec3f pivot, radial; std::optional<SurfaceHit> hit; };

// Rays only measure the foundation envelope. Outer locks never come through
// this helper. Stop at the near-side core so a missing front/side section
// cannot borrow the opposite curtain.
PeelSample measure(const SourceAnalysis& src, Vec3f pivot, Vec3f radial, float reach, float clearance) {
    return {pivot, radial, ray_cast(src.mesh, src.exterior_bvh, pivot + radial * reach,
                                   radial * -1.f, reach - clearance)};
}
} // namespace

std::vector<LockIR> generate_recessed_base_shell_layer0(const SourceAnalysis& src,
                                                        const std::optional<FlatFringe>& fringe) {
    std::vector<LockIR> result;
    if (src.exterior_bvh.nodes.empty()) return result;
    const auto& box = src.exterior_bvh.root_bounds;
    const auto head = src.cranial.head_center;
    const float r = src.cranial.skull_radius;
    const float reach = length(box.max - box.min) + r;
    const float pitch = tau / peel_count;
    const float equator = head.z + .06f * r;
    const auto metres = src.frame.world_units_per_canonical_unit * src.frame.meters_per_world_unit;
    for (int lane = 0; lane < peel_count; ++lane) {
        const float a = pitch * (float(lane) + .5f);
        const Vec3f horizontal{std::cos(a), std::sin(a), 0.f};
        const auto& part = src.parting;
        Vec3f anchor{part.whorl_center.x, part.whorl_center.y, equator};
        auto shoulder = anchor;
        if (part.split()) {
            const auto on_part = [&](float offset) {
                const auto k = part.at(std::clamp(anchor.x + offset, part.knots.front().x, part.knots.back().x));
                return Vec3f{k.x, k.y, equator};
            };
            shoulder = on_part(.35f * r * horizontal.x);
            anchor = on_part(-.12f * r * horizontal.x);
        }
        const Vec3f center{head.x, head.y, equator};
        const bool front_bank = horizontal.x > .53f;
        // The undercoat never owns the fringe, including styles with a
        // genuine blunt rim. Keep its front petals above the open brow.
        const float brow = fringe ? fringe->z : src.cavity.brow_hem_z;
        float end_z = box.min.z;
        if (front_bank) end_z = std::max(head.z + .68f * r, brow + .14f * r);
        std::vector<PeelSample> path;
        for (int j = 0; j <= roof_samples; ++j) {
            const float u = float(j) / roof_samples;
            const float theta = u * tau * .25f;
            const auto d = horizontal * std::sin(theta) + Vec3f{0, 0, std::cos(theta)};
            // A staggered parting apex seals the pole. Below it, the rear
            // shoulder follows the corresponding parting bank so moving
            // the root does not pull in the whole upper back envelope.
            const float drift = horizontal.x < 0.f ? smooth((u - .12f) / .23f) * (1.f - smooth((u - .62f) / .38f)) : 0.f;
            const auto pivot = anchor + (center - anchor) * smooth(u) + (shoulder - anchor) * (drift);
            auto p = measure(src, pivot, d, reach, .24f * r);
            if (p.hit && front_bank && p.hit->position.z < end_z) break;
            path.push_back(p);
        }
        if (end_z < equator && path.size() == roof_samples + 1) {
            int missing = 0;
            for (int j = 1; j <= hem_samples; ++j) {
                const float z = std::lerp(equator, end_z, float(j) / hem_samples);
                auto p = measure(src, {head.x, head.y, z}, horizontal, reach, (front_bank ? .48f : .19f) * r);
                if (!p.hit) {
                    if (++missing >= 5) break;
                } else missing = 0;
                path.push_back(p);
            }
        }
        while (!path.empty() && !path.back().hit) path.pop_back();
        if (path.size() < 7) continue;
        // Fit a low-frequency radius, not a sequence of ray-hit positions.
        // This avoids zig-zags in Z when the roof ray crosses raised locks.
        // Limit interpolation to the near bank, using the local measured
        // lower envelope so bridging narrow absent rays doesn't inflate it.
        std::vector<float> radial(path.size());
        for (std::size_t i = 0; i < path.size(); ++i) {
            double sum = 0., weight = 0.;
            const auto& p = path[i];
            for (std::size_t j = 0; j < path.size(); ++j) {
                const auto& q = path[j];
                if (!q.hit) continue;
                const float d = length(q.pivot + q.radial * r - p.pivot - p.radial * r) / r;
                if (d > 1.20f) continue;
                const double sigma = horizontal.x < 0.f && i < roof_samples ? .32 : .40;
                const double w = std::exp(-double(d * d) / (sigma * sigma));
                sum += w * (reach - q.hit->distance);
                weight += w;
            }
            radial[i] = weight > 0. ? float(sum / weight) : .78f * r;
        }
        std::vector<float> widths;
        for (std::size_t i = 0; i < path.size(); ++i)
            widths.push_back(pitch * radial[i] * dot(path[i].radial, horizontal));
        std::ranges::sort(widths);
        const float width = widths[3 * widths.size() / 4] *
            std::lerp(1.12f, 1.90f, smooth((-horizontal.x + .08f) / .65f));
        LockIR lock;
        lock.role = LockRole::BackBaseCurtain;
        lock.recessed_base = true;
        lock.terminal = RibbonTerminal::pointed;
        auto& spine = lock.spine_pts;
        SurfaceRef witness = path.back().hit->ref;
        for (std::size_t i = 0; i < path.size(); ++i) {
            const auto& p = path[i];
            if (p.hit) witness = p.hit->ref;
            RibbonLockStation s;
            // This is only a fair seed for the ring planner. Final emission
            // verifies each vertex against the local roof and cavity, and
            // clips any unsupported continuation.
            const float roof = p.hit ? std::min(radial[i], reach - p.hit->distance) : radial[i];
            // A sector with a deeply recessed local fold shouldn't carve a
            // kink into the fitted shell. Smooth the constraint over shifts
            // small enough to leave the shell an underlay.
            float fitted = std::lerp(radial[i], roof, .06f);
            if (p.hit && horizontal.x < 0.f && i < roof_samples) {
                // Retain supported volume at the rear shoulder where a
                // radius averaged across the crown and curtain can fall
                // too far inward. This correction never exceeds the hit.
                const float support = smooth(float(i) / 6.f) * (1.f - smooth((float(i) - 17.f) / 7.f));
                fitted += support * std::clamp(.44f * (reach - p.hit->distance - fitted), 0.f, .075f * r);
            }
            s.position = p.pivot + p.radial * (fitted - .032f * r - .018f * width);
            s.normal = p.radial;
            s.surface = witness;
            s.half_width_left = s.half_width_right = .5f * width;
            if (!spine.empty())
                s.arc_s = spine.back().arc_s + metres * length(s.position - spine.back().position);
            spine.push_back(s);
        }
        if (spine.back().arc_s < .55f * r * metres) continue;
        // Start just beyond the parting on the same meridian. A zero-width
        // apex lies under the adjacent petals, not at the shared pole.
        spine.front().position = spine.front().position + unit(spine.front().position - spine[1].position) * (.018f * r);
        spine.front().arc_s = 0.;
        for (std::size_t i = 1; i < spine.size(); ++i)
            spine[i].arc_s = spine[i - 1].arc_s + metres * length(spine[i].position - spine[i - 1].position);
        for (std::size_t i = 0; i < spine.size(); ++i) {
            auto& s = spine[i];
            s.arc_u = s.arc_s / spine.back().arc_s;
            s.tangent = unit(spine[std::min(i + 1, spine.size() - 1)].position - spine[i ? i - 1 : 0].position);
            s.binormal = unit(cross(s.tangent, s.normal));
            s.normal = cross(s.binormal, s.tangent);
        }
        if (const auto pin = pin_to_scalp(src.scalp, spine.front().position)) lock.root_pin = *pin;
        result.push_back(std::move(lock));
    }
    return result;
}

} // namespace mtg
#endif
