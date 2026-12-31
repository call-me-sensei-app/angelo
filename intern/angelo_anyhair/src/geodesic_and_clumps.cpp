#include <cmath> // INFINITY in groom_internal.hpp

#include "geodesic_internal.hpp"
#include "tail_gather.hpp"
#include <numbers>
#if defined(MTG_BUILD_CARDS_V2)
#include "structural_evidence.hpp"
#endif

#include <algorithm>
#include <chrono>
#include <ostream>
#include <functional>
#include <iterator>
#include <limits>
#include <map>
#include <numeric>
#include <queue>
#include <unordered_set>
#include <unordered_map>
#include <utility>

namespace mtg {
using namespace geodesic_detail;
namespace {
constexpr Vec3f center_bary{1.f / 3, 1.f / 3, 1.f / 3};
PathSample sample(const SourceAnalysis &a, SurfaceRef r) {
    return {position(a, r), a.faces[r.face].normal, r};
}
bool accent(FeatureKind k) {
    return k != FeatureKind::sheet && k != FeatureKind::posterior;
}
struct LinkEnd {
    FaceId other;
    std::int32_t link;
};
using QueueItem = std::pair<float, FaceId>;

// The potential supplies a preferred orientation at the seed. The integrator
// never visits a graph parent or requires the potential to decrease at a crossing.

// A tube has two varying normal directions and one nearly null direction.
// Estimate that axis across the section, not from the texture or gravity at
// a single face. The component key keeps adjacent, crossing locks separate.
struct TubeSection {
    ComponentId component;
    std::array<float, 6> tensor{};
    Vec3f axis{};
    float confidence{};
};
using TubeSections = std::unordered_map<Cell, std::vector<TubeSection>, CellHash>;

void fit_tube_axis(TubeSection &section, const std::array<float, 6> &m) {
    const float mass = m[0] + m[3] + m[5];
    if (mass <= 0.f)
        return;
    float a[3][3] = {{m[0], m[1], m[2]}, {m[1], m[3], m[4]}, {m[2], m[4], m[5]}};
    Vec3f axes[3] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
    for (int sweep = 0; sweep < 5; ++sweep) {
        for (int i = 0; i < 2; ++i) {
            for (int j = i + 1; j < 3; ++j) {
                const float p = a[i][j];
                if (std::abs(p) < 1e-5f * mass)
                    continue;
                const float t = (a[j][j] - a[i][i]) / (2.f * p);
                const float h = std::copysign(1.f / (std::abs(t) + std::hypot(1.f, t)), t);
                const float c = 1.f / std::hypot(1.f, h), sn = h * c;
                const int k = 3 - i - j;
                const float x = a[k][i], y = a[k][j];
                a[k][i] = a[i][k] = c * x - sn * y;
                a[k][j] = a[j][k] = sn * x + c * y;
                a[i][i] -= h * p;
                a[j][j] += h * p;
                a[i][j] = a[j][i] = 0.f;
                const auto previous = axes[i];
                axes[i] = previous * c - axes[j] * sn;
                axes[j] = previous * sn + axes[j] * c;
            }
        }
    }
    const float eig[3] = {a[0][0], a[1][1], a[2][2]};
    const int first = int(std::min_element(eig, eig + 3) - eig);
    const float small = std::max(0.f, eig[first] / mass);
    const float middle = std::min(eig[(first + 1) % 3], eig[(first + 2) % 3]) / mass;
    section.axis = axes[first];
    section.confidence = smooth((middle - .075f) / .125f) * smooth((.57f - small / std::max(middle, .01f)) / .42f);
}

TubeSections measure_tube_axes(const SourceAnalysis &a, const FlowAndFeatures &f, float inverse_pitch) {
    TubeSections cells;
    const auto head = a.cranial.head_center;
    const float radius = a.cranial.skull_radius;
    for (std::size_t i = 0; i < a.faces.size(); ++i) {
        if (f.feature_by_face[i] < 0)
            continue;
        const auto p = position(a, {FaceId(i), center_bary});
        if (p.z > head.z + .10f * radius)
            continue;
        const auto &face = a.faces[i];
        auto &sections = cells[cell_at(p, inverse_pitch)];
        auto it = std::find_if(sections.begin(), sections.end(), [&](const TubeSection &s) { return s.component == face.component; });
        if (it == sections.end())
            it = sections.insert(sections.end(), TubeSection{face.component});
        const auto n = face.normal;
        const std::array<float, 6> terms{n.x * n.x, n.x * n.y, n.x * n.z, n.y * n.y, n.y * n.z, n.z * n.z};
        for (std::size_t j = 0; j < terms.size(); ++j)
            it->tensor[j] += face.twice_area * terms[j];
    }
    for (auto &[cell, sections] : cells) {
        for (auto &section : sections) {
            std::array<float, 6> tensor{};
            for (int dz = -1; dz <= 1; ++dz) {
                for (int dy = -1; dy <= 1; ++dy) {
                    for (int dx = -1; dx <= 1; ++dx) {
                        const auto near = cells.find({cell.x + dx, cell.y + dy, cell.z + dz});
                        if (near == cells.end())
                            continue;
                        const float weight = 1.f / (1.f + float(dx * dx + dy * dy + dz * dz));
                        for (const auto &neighbor : near->second) {
                            if (neighbor.component == section.component)
                                for (std::size_t j = 0; j < tensor.size(); ++j)
                                    tensor[j] += weight * neighbor.tensor[j];
                        }
                    }
                }
            }
            fit_tube_axis(section, tensor);
        }
    }
    return cells;
}

// Ahoge and mounted coils keep their attachment-derived orientation.
bool uses_neural_direction(FeatureKind feat) {
    return feat != FeatureKind::ahoge && feat != FeatureKind::updo_coil;
}

std::vector<Vec3f> directed_field(const SourceAnalysis &a, const FlowAndFeatures &f, const GeodesicField &g,
                                 const SolveOptions &o, const MtgNeuralFlowPriorV1 *prior = nullptr) {
    const float inverse_pitch = 1.f / a.frame.canonical_mm(9.f);
    const auto tube = measure_tube_axes(a, f, inverse_pitch);
    std::vector<Vec3f> field(a.faces.size());
    parallel_ranges(field.size(), o.thread_count, 4096, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            if (f.feature_by_face[i] < 0)
                continue;
            const auto n = a.faces[i].normal;
            const auto p = position(a, {FaceId(i), center_bary});
            const auto &tri = a.mesh.triangles[i];
            Vec3f gradient{};
            if (std::isfinite(g.distance[i]))
                for (int k = 0; k < 3; ++k) {
                    const auto h = neighbor(a, f, FaceId(i), k);
                    if (h < 0 || !std::isfinite(g.distance[h / 3]))
                        continue;
                    const auto e = a.mesh.vertices[tri[(k + 2) % 3]] - a.mesh.vertices[tri[(k + 1) % 3]];
                    gradient = gradient + unit(cross(e, n)) * (g.distance[h / 3] - g.distance[i]);
                }
            const float r = a.cranial.skull_radius;
            const auto head = a.cranial.head_center;
            const auto feat = kind(f, f.feature_by_face[i]);
            const bool forehead = p.x > head.x + .40f * r && std::abs(p.y - head.y) < .86f * r;
            auto down = unit(tangent({0, 0, -1}, n));
            const auto from_crown = unit(tangent(p - a.cranial.crown_center, n));
            auto reference = unit(from_crown * .62f + down * (.12f + .52f * (1 - std::abs(n.z))));
            auto axis = f.flow[i].tangent_axis;
            // Preserve the measured curvature line on each plump lobe. Its
            // longitudinal axis resolves polarity and stabilizes blunt ends;
            // neither gravity, the part nor a pull to the bun defines this arc.
            if (f.relief_lobe(a.faces[i].component)) {
                const auto along = tangent(f.relief_axes[a.faces[i].component], n);
                if (dot(axis, along) < 0.f)
                    axis = axis * -1.f;
                field[i] = unit(mix(unit(along), axis, .85f * f.flow[i].coherence));
                continue;
            }
            const auto intrinsic = unit(tangent(gradient, n));
            const auto apply_prior = [&](Vec3f axis) {
                if (prior && uses_neural_direction(feat)) {
                    const auto d = neural_tangent(*prior, i, n);
                    if (dot(d, d) > 0.f) {
                        // Trust neural root->tip polarity to prevent 180-degree flips on curls/bangs/updos.
                        if (dot(axis, d) < 0.f)
                            axis = axis * -1.f;
                        // Attenuate angular steering where intrinsic flow coherence is already strong
                        // (e.g. narrow VRoid strips / sharp tubes) so ~13 deg neural variance never
                        // steers streamlines sideways off thin hair ribbons.
                        const float conf = prior->face_confidence[i];
                        const float uncertainty = 1.f - std::clamp(f.flow[i].coherence, 0.f, 1.f);
                        const float weight = std::clamp(
                            prior->flow_blend_weight * conf * (.15f + .75f * uncertainty), 0.f, .85f);
                        axis = unit(mix(axis, d, weight));
                    }
                }
                return axis;
            };
            const auto follow_tube = [&](Vec3f axis) {
                if (p.z >= head.z - .37f * r)
                    return axis;
                const auto cell = tube.find(cell_at(p, inverse_pitch));
                if (cell != tube.end()) {
                    for (const auto &section : cell->second) {
                        if (section.component != a.faces[i].component || section.confidence <= .05f)
                            continue;
                        auto longitudinal = unit(tangent(section.axis, n));
                        const float projection = length(tangent(section.axis, n));
                        if (projection < .62f)
                            break;
                        // Prefer the attachment gradient to orient the line,
                        // even where the tube rises or levels in world space.
                        const float sign = dot(longitudinal, intrinsic);
                        if ((std::abs(sign) > .34f ? sign : dot(longitudinal, axis)) < 0.f)
                            longitudinal = longitudinal * -1.f;
                        if (dot(axis, longitudinal) < 0.f)
                            axis = axis * -1.f;
                        const float weight = feat == FeatureKind::braid_lobe ? .83f : .91f;
                        axis = unit(mix(axis, longitudinal, weight * section.confidence));
                        break;
                    }
                }
                return axis;
            };
            const bool pulled_updo_sheet = !accent(feat) && f.gather_domain(p - head, r);
            const bool gathered = pulled_updo_sheet && allows_ascending_tip(a, f, f.feature_by_face[i], p);
            if (feat == FeatureKind::ahoge || feat == FeatureKind::thin_wisp || feat == FeatureKind::drill ||
                (!gathered && forehead && std::abs(axis.z) < .52f && f.flow[i].coherence > .52f)) {
                if (dot(axis, intrinsic) < 0.f)
                    axis = axis * -1.f;
                // The gradient supplies longitudinal direction through a
                // horizontal arch or hooked end where projected gravity is transverse.
                axis = length(intrinsic) > .5f ? unit(mix(axis, intrinsic, feat == FeatureKind::ahoge ? .90f : .60f)) : axis;
                field[i] = apply_prior(feat == FeatureKind::ahoge ? axis : follow_tube(axis));
                continue;
            }
            if (f.has_updo_bun && feat == FeatureKind::updo_coil) {
                const auto swirl = unit(tangent(cross({0, 1, 0}, p - f.updo_gather), n));
                const auto coil_ref = length(gradient) > 1e-6f ? unit(gradient) : (length(swirl) > .1f ? swirl : reference);
                field[i] = dot(axis, coil_ref) < 0 ? axis * -1 : axis;
                continue;
            }
            if (pulled_updo_sheet) {
                // A straight pull from below the temporal hairline projects
                // back to a follicle outside the fitted bed. Sweep around the
                // cranial axis first, then lift into the tie. Attenuate the
                // detour on the far bank of an off-center gather.
                const auto q = (p - head) * (1.f / r);
                const auto delta = f.updo_gather - p;
                const float side = smooth((std::abs(q.y) - .53f) / .30f);
                const float bank = smooth(.5f + std::copysign(1.f, q.y) * (f.updo_gather.y - head.y) / r);
                const float low = smooth(-q.z / .64f);
                const float temple = side * bank * smooth((q.x + .78f + .12f * low) / .50f) * smooth((.55f - q.z) / .50f);
                const float slope = std::clamp(2.f * (q.z - .30f), -1.80f, 0.f) * smooth((q.x + .40f + .30f * low) / .50f);
                const auto sweep = unit(tangent({-std::abs(q.y), std::copysign(1.f, q.y) * q.x, slope}, n));
                const auto to_bun = unit(mix(unit(tangent(delta, n)), sweep, temple));
                if (length(to_bun) > .1f)
                    reference = to_bun;
            }
            if (dot(axis, reference) < 0)
                axis = axis * -1;
            if (!pulled_updo_sheet && forehead && length(down) > .1f && p.z < a.cranial.crown_center.z - .22f * r) {
                if (dot(axis, down) < 0)
                    axis = axis * -1;
                const float curl = .34f + .33f * f.flow[i].coherence;
                axis = unit(mix(down, axis, curl));
            } else if (length(reference) > .1f) {
                const float trust = pulled_updo_sheet ? (.12f + .19f * f.flow[i].coherence)
                                                      : (.60f + .32f * f.flow[i].coherence);
                axis = unit(mix(reference, axis, trust));
            }
            const auto sign_reference =
                pulled_updo_sheet ? reference : (reference + unit(gradient) * .26f);
            axis = dot(axis, sign_reference) < 0 ? axis * -1 : axis;
            // Apply neural directed root->tip prior BEFORE crown parting/whorl fanning and
            // tube-axis alignment so curls, waves, bangs, and back curtains follow neural
            // direction without clobbering clean radial parting/whorl alignment at the crown.
            axis = apply_prior(axis);
            if (!pulled_updo_sheet && feat != FeatureKind::braid_lobe) {
                const auto &part = a.parting;
                const float distance = part.distance(p);
                const float mm = a.frame.canonical_mm(1);
                const float crown = smooth((p.z - head.z - .45f * r) / (.45f * r));
                if (length(intrinsic) > .5f && crown > 0.f) {
                    const float align = dot(axis, intrinsic);
                    if (align < 0.f)
                        axis = axis * -1.f;
                    const float anomalous = 1.f - smooth(std::abs(align) / .58f);
                    axis = unit(mix(axis, intrinsic, crown * (.24f + .52f * anomalous +
                                                             .16f * (1.f - f.flow[i].coherence))));
                }
                if (part.split() && crown > 0.f && std::abs(distance) < .66f * r) {
                    const float from_end = std::min(p.x - part.knots.front().x, part.knots.back().x - p.x);
                    const float end_fade = smooth((from_end + 10.f * mm) / (28.f * mm));
                    const float slope = (part.at(p.x + 4.f * mm).y - part.at(p.x - 4.f * mm).y) / (8.f * mm);
                    const float side = std::copysign(1.f, distance);
                    const auto bank = unit(tangent({-.16f - side * slope, side, 0.f}, n));
                    const float weight = end_fade * crown * (1.f - smooth(std::abs(distance) / (.66f * r)));
                    if (dot(axis, bank) < 0.f && weight > .5f)
                        axis = axis * -1.f;
                    axis = unit(mix(axis, bank, weight));
                } else if (part.mode == MTG_PART_WHORL && n.z > .35f && p.z > head.z + .82f * r) {
                    const Vec3f radial{p.x - part.whorl_center.x, p.y - part.whorl_center.y, 0.f};
                    if (length(radial) < .48f * r && length(radial) > 1e-5f) {
                        const auto fan = unit(tangent(radial + cross({0.f, 0.f, 1.f}, radial) * .24f, n));
                        if (dot(axis, fan) < 0.f)
                            axis = axis * -1.f;
                        axis = unit(mix(axis, fan, .82f * (1.f - smooth(length(radial) / (.48f * r)))));
                    }
                }
            }
            if (!pulled_updo_sheet)
                axis = follow_tube(axis);
            field[i] = axis;
        }
    });
    return field;
}

struct Exit {
    int edge{-1};
    float distance{};
    Vec3f derivative;
};

Exit triangle_exit(const SourceAnalysis &a, SurfaceRef ref, Vec3f heading, int entered) {
    const auto &tri = a.mesh.triangles[ref.face];
    const auto &v = a.mesh.vertices;
    const auto &info = a.faces[ref.face];
    std::array<float, 3> w{ref.barycentric.x, ref.barycentric.y, ref.barycentric.z}, dw{};
    Exit out{-1, INFINITY, {}};
    for (int k = 0; k < 3; ++k) {
        const auto e = v[tri[(k + 2) % 3]] - v[tri[(k + 1) % 3]];
        dw[k] = dot(cross(info.normal, e), heading) / info.twice_area;
        if (dw[k] < -1e-7f) {
            if (k == entered)
                return {};
            float t = -w[k] / dw[k];
            if (t >= 0 && t < out.distance) {
                out.edge = k;
                out.distance = t;
            }
        }
    }
    out.derivative = {dw[0], dw[1], dw[2]};
    return out;
}

// A sheet can continue into the bun mesh across a feature boundary. Use
// the measured coil envelope as well as the seed label to protect its wrap.
bool pulled_sheet(const SourceAnalysis &a, const FlowAndFeatures &f, FeatureId id, Vec3f p) {
    return f.has_updo_bun && id >= 0 && !accent(kind(f, id)) && allows_ascending_tip(a, f, id, p) &&
           (length(p - f.updo_center) > f.updo_coil_reach ||
            length(p - a.cranial.head_center) < 1.36f * a.cranial.skull_radius);
}

// Integrate each open arm through real hinge crossings. Barycentric edge
// fractions are carried into the receiving triangle without rounding to an
// edge midpoint. Keep the transported heading through low-confidence turns.
std::vector<PathSample> trace_arm(const SourceAnalysis &a, const FlowAndFeatures &f, const GeodesicField &g,
                                  std::span<const Vec3f> field, SurfaceRef ref, float sign, float limit,
#if defined(MTG_BUILD_CARDS_V2)
                                  bool axial, bool card_flow = false) {
#else
                                  bool axial) {
#endif
    const float radius = a.cranial.skull_radius;
    auto heading = field[ref.face] * sign;
    const auto component = a.faces[ref.face].component;
    const bool relief = f.relief_lobe(component);
    std::vector<PathSample> path{sample(a, ref)};
    path.reserve(48);
    float traveled = 0, saved = 0;
    int entered = -1;
    const float spacing = std::min(.014f * radius, a.frame.canonical_mm(1.4f));
    std::vector<float> stations{0.f};
    float farthest = sign * g.distance[ref.face];
    auto axial_end = path.size();
    float axial_station = 0.f;
    unsigned crown_end = 0;
    float crown_progress = -INFINITY, crown_station = 0.f;
    // Transport is sign-ambiguous on a line field, but the pulled sheet
    // has a sink. Do not transport one bank backwards out of the throat
    // and around the opposite bank. The coil itself has no such potential.
    const auto seed = path.front().position;
    const bool pulled = !relief && pulled_sheet(a, f, f.feature_by_face[ref.face], seed);
    float best_pull = -sign * length(seed - f.updo_gather);
    std::size_t pull_end = 1;
    unsigned handoffs = 0;
    for (int step = 0; step < 8192 && traveled < limit; ++step) {
        auto line = field[ref.face];
        // Stop at the upstream fringe; an ordinary descending lock must
        // not continue backwards through the signed sheet either.
        if (step && f.has_updo_bun) {
            const bool on_cap = pulled_sheet(a, f, f.feature_by_face[ref.face], path.back().position);
            if ((pulled && sign < 0.f && !on_cap) || (!pulled && on_cap && dot(line, heading) * sign < 0.f))
                break;
        }
        if (dot(line, heading) < 0)
            line = line * -1;
        auto dir = step ? unit(mix(heading, line, .34f + .28f * f.flow[ref.face].coherence)) : heading;
#if defined(MTG_BUILD_CARDS_V2)
        const bool plait = card_flow && !f.braids.section_by_face.empty() && f.braids.section_by_face[ref.face] >= 0;
        if (plait && step) {
            // Where the plait has an observed axis, preserve the signed
            // longitudinal direction rather than following a return around a lobe.
            const auto axial = field[ref.face] * sign;
            if (dot(axial, dir) > -.42f)
                dir = unit(mix(dir, axial, .67f));
        }
#endif
        auto exit = triangle_exit(a, ref, dir, entered);
        if (exit.edge < 0) {
            dir = heading;
            exit = triangle_exit(a, ref, dir, entered);
        }
        // A rounded lobe has no open rim: stop at its longitudinal end
        // instead of integrating around the cap and back along the underside.
        if (exit.edge < 0 || (relief && dot(dir, f.relief_axes[component]) * sign < .52f))
            break;
        const float advance = std::min(exit.distance, limit - traveled);
        auto bary = ref.barycentric + exit.derivative * advance;
        std::array<float, 3> w{std::max(0.f, bary.x), std::max(0.f, bary.y), std::max(0.f, bary.z)};
        const bool last = advance < exit.distance;
        if (!last)
            w[exit.edge] = 0;
        const auto sum = w[0] + w[1] + w[2];
        if (!(sum > 0))
            break;
        const SurfaceRef hit{ref.face, {w[0] / sum, w[1] / sum, w[2] / sum}};
        auto p = sample(a, hit);
        if (!relief && !f.has_updo_bun && raised_region(a, f, ref.face) < 0 &&
            kind(f, f.feature_by_face[ref.face]) != FeatureKind::ahoge &&
#if defined(MTG_BUILD_CARDS_V2)
            crosses_part(a, path.back().position, p.position)) {
            if (card_flow && sign < 0.f) {
                const auto start = sample(a, ref);
                const float from = a.parting.distance(start.position);
                const float to = a.parting.distance(p.position);
                if (from * to <= 0.f && std::abs(from - to) > 1e-8f) {
                    const auto seam = sample(a, {ref.face, mix(ref.barycentric, hit.barycentric,
                                                               std::clamp(from / (from - to), 0.f, 1.f))});
                    if (length(seam.position - path.back().position) > 1e-8f)
                        path.push_back(seam);
                }
            }
            break;
        }
        auto h = last ? invalid_id : neighbor(a, f, ref.face, exit.edge);
        if (card_flow && h < 0 && !last) {
            // A segmentation boundary may cut a continuous sheet. Cross only
            // a real welded hinge with compatible surface normals and flow.
            const auto twin = a.topology.twin[3 * std::size_t(ref.face) + exit.edge];
            if (twin >= 0 && f.feature_by_face[twin / 3] >= 0 &&
                raised_region(a, f, ref.face) == raised_region(a, f, twin / 3) &&
                dot(a.faces[ref.face].normal, a.faces[twin / 3].normal) > .42f &&
                std::abs(dot(hinge_transport(a, 3 * ref.face + exit.edge, dir), field[twin / 3])) > .58f)
                h = twin;
        }
#else
            crosses_part(a, path.back().position, p.position))
            break;
        const auto h = last ? invalid_id : neighbor(a, f, ref.face, exit.edge);
#endif
        traveled += advance;
        if (traveled - saved >= spacing || h < 0) {
            bool returned = false;
            const float clearance = std::min(.009f * radius, a.frame.canonical_mm(.65f));
            for (std::size_t j = 0; j + 3 < path.size() && traveled - stations[j + 1] > .072f * radius; ++j) {
                const auto span = path[j + 1].position - path[j].position;
                const auto relative = p.position - path[j].position;
                const float t = std::clamp(dot(relative, span) / dot(span, span), 0.f, 1.f);
                if (length(relative - span * t) < clearance) {
                    returned = true;
                    break;
                }
            }
            if (returned)
                break;
            if (length(p.position - path.back().position) > 1e-8f) {
                path.push_back(p);
                stations.push_back(traveled);
                saved = traveled;
                const auto relative = p.position - a.cranial.head_center;
                const auto feature = kind(f, f.feature_by_face[ref.face]);
                if (pulled) {
                    const float progress = -sign * length(p.position - f.updo_gather);
                    // Below the rim, distance to the tie can initially grow.
                    // Require signed rearward progress instead, and only on
                    // the lateral sweep. Keep the throat/return guard intact.
                    const bool temple = relative.z < .20f * radius && std::abs(relative.y) > .60f * radius &&
                        sign * (p.position.x - path[pull_end - 1].position.x) < 0.f && dir.x * sign < -.25f;
                    if (progress >= best_pull || temple) {
                        best_pull = progress;
                        pull_end = path.size();
                    } else if (best_pull - progress > .085f * radius ||
                               traveled - stations[pull_end - 1] > .24f * radius) {
                        path.resize(pull_end);
                        break;
                    }
                }
                const bool regular_crown = !f.has_updo_bun && raised_region(a, f, ref.face) < 0 &&
                    (feature == FeatureKind::sheet || feature == FeatureKind::posterior || feature == FeatureKind::bang ||
                     (crown_end && feature == FeatureKind::decorative_curl)) &&
                    relative.z > .43f * radius && relative.z < 1.30f * radius &&
                    std::hypot(relative.x, relative.y) < 1.37f * radius;
                if (regular_crown && std::isfinite(g.distance[ref.face])) {
                    const float progress = sign * g.distance[ref.face];
                    if (progress >= crown_progress) {
                        crown_progress = progress;
                        crown_station = traveled;
                        crown_end = unsigned(path.size());
                    } else if (crown_end && traveled - crown_station > .15f * radius &&
                               crown_progress - progress > .12f * radius && dot(dir, field[ref.face] * sign) < -.45f) {
                        // A coherent opposing heading combined with sustained
                        // potential loss identifies a return into a neighboring
                        // crown stroke. Preserve the supported turning arm.
                        path.resize(crown_end);
                        break;
                    }
                } else {
                    crown_end = 0;
                    crown_progress = -INFINITY;
                }
                if (axial && std::isfinite(g.distance[ref.face])) {
                    const float station = sign * g.distance[ref.face];
                    if (!std::isfinite(farthest) || station >= farthest) {
                        farthest = station;
                        axial_end = path.size();
                        axial_station = traveled;
                    } else if (sign > 0.f && axial_end > 3 && relative.z < -1.9f * radius &&
                               feature != FeatureKind::drill && traveled - axial_station > a.frame.canonical_mm(6.f) &&
                               farthest - station > a.frame.canonical_mm(2.5f)) {
                        // On a rounded tip, the descending geodesic can wrap
                        // onto the other wall without travelling a skull-scale
                        // distance. Require a nearby, opposing stroke across
                        // the tube before ending at the last distal station.
                        const float mm = a.frame.canonical_mm(1.f);
                        const auto step_axis = unit(p.position - path[path.size() - 3].position);
                        bool repeats = false;
                        for (std::size_t j = axial_end - 1; j > 2 && traveled - stations[j] < 83.f * mm; --j) {
                            if (traveled - stations[j] < 15.f * mm)
                                continue;
                            const auto offset = p.position - path[j].position;
                            const float gap = length(offset);
                            const auto prior = unit(path[j].position - path[j - 2].position);
                            if (gap < 24.f * mm && dot(prior, step_axis) < -.58f &&
                                std::abs(dot(offset, prior)) < .62f * gap &&
                                dot(path[j].outward, p.outward) < .55f &&
                                a.faces[path[j].support.face].component == a.faces[p.support.face].component) {
                                repeats = true;
                                break;
                            }
                        }
                        if (repeats || (traveled - axial_station > .24f * radius && farthest - station > .14f * radius)) {
                            path.resize(axial_end);
                            break;
                        }
                    } else if (axial_end > 3 && traveled - axial_station > .24f * radius &&
                               farthest - station > .14f * radius) {
                        // A curl can turn in world Z. A sustained return in
                        // attachment distance revisits the same lock instead.
                        path.resize(axial_end);
                        break;
                    }
                }
            }
        }
        if (h < 0) {
            if (relief)
                break;
#if defined(MTG_BUILD_CARDS_V2)
            const bool can_resume = card_flow && p.position.z < a.cranial.head_center.z - .25f * radius;
            if (last || handoffs >= (card_flow ? 8u : 3u) || path.size() < 4 ||
                (!can_resume && (sign < 0.f || p.position.z > a.cranial.head_center.z - .65f * radius ||
                 a.topology.twin[3 * std::size_t(ref.face) + exit.edge] >= 0)))
                break;
#else
            if (last || sign < 0.f || handoffs >= 3 || path.size() < 4 ||
                p.position.z > a.cranial.head_center.z - .65f * radius ||
                a.topology.twin[3 * std::size_t(ref.face) + exit.edge] >= 0)
                break;
#endif
            const float mm = a.frame.canonical_mm(1.f);
            const auto &wall = a.faces[ref.face];
            std::optional<SurfaceHit> continuation;
            for (float step : {2.6f, 4.5f, 6.4f}) {
                const auto q = nearest_exterior(a, p.position + dir * (step * mm), 1.8f * mm,
                                                {wall.normal, .18f});
                if (!q || q->ref.face == ref.face || length(q->position - p.position) < 1.6f * mm ||
                    f.feature_by_face[q->ref.face] < 0 || f.relief_lobe(a.faces[q->ref.face].component))
                    continue;
                const auto chord = unit(q->position - p.position);
                const auto axis = field[q->ref.face];
                if (dot(chord, dir) < .86f || std::abs(dot(axis, chord)) < .69f ||
                    crosses_cavity(a, p.position, q->position) ||
                    !source_span_supported(a, p.position, q->position, 2.2f * mm))
                    continue;
                if (std::any_of(path.begin(), path.end() - 2, [&](const PathSample &prior) {
                        return length(prior.position - q->position) < 1.3f * mm;
                    }))
                    continue;
                continuation = q;
                break;
            }
#if defined(MTG_BUILD_CARDS_V2)
            if (!continuation && can_resume) {
                // At a fold, the transported heading may only see the wall
                // it just left. Probe a forward cone and require support
                // between the two source faces over the entire short turn.
                const auto lateral = unit(cross(wall.normal, dir));
                for (float reach : {3.2f, 5.8f, 8.4f}) {
                    float best = 0.f;
                    for (float side : {0.f, -.37f, .37f, -.68f, .68f}) {
                        const auto probe = p.position + unit(dir + lateral * side) * (reach * mm);
                        const auto q = nearest_exterior(a, probe, 1.85f * mm, {wall.normal, -.15f});
                        if (!q || q->ref.face == ref.face || f.feature_by_face[q->ref.face] < 0 ||
                            raised_region(a, f, ref.face) != raised_region(a, f, q->ref.face))
                            continue;
                        const auto span = q->position - p.position;
                        const auto chord = unit(span);
                        const float forward = dot(chord, dir);
                        const float agreement = dot(chord, field[q->ref.face] * sign);
                        const float progress = sign * (g.distance[q->ref.face] - g.distance[ref.face]);
                        if (forward < .68f || agreement < .52f || progress < -1.5f * mm ||
                            length(span) < 1.6f * mm || crosses_cavity(a, p.position, q->position) ||
                            !source_span_supported(a, p.position, q->position, 1.65f * mm) ||
                            std::ranges::any_of(path, [&](const auto &prior) {
                                return length(prior.position - q->position) < 1.3f * mm;
                            }))
                            continue;
                        const float score = forward + agreement;
                        if (score > best) {
                            best = score;
                            continuation = q;
                        }
                    }
                    if (continuation)
                        break;
                }
            }
#endif
            if (!continuation)
                break;
            const auto &q = *continuation;
            ref = {q.ref.face, mix(q.ref.barycentric, center_bary, .012f)};
            heading = unit(tangent(dir, a.faces[ref.face].normal));
            traveled += length(q.position - p.position);
            entered = -1;
            ++handoffs;
            continue;
        }
        heading = hinge_transport(a, 3 * ref.face + exit.edge, dir);
        ref = across(a, hit, h, exit.edge);
        entered = h % 3;
    }
    return path;
}

} // namespace

std::optional<ScalpPin> geodesic_detail::region_pin(const SourceAnalysis &a, Vec3f point, float reach,
                                   Vec3f hint, const ScalpPin *previous) {
    if (!a.scalp.is_explicit)
        return pin_to_scalp(a.scalp, point);
    ScalpProjectionFilter filter;
    filter.backface_tolerance = a.frame.scene_mm(.05f);
    if (previous) {
        filter.island = a.scalp.face_binding[previous->triangle].island;
        filter.normal_hint = scalp_normal(a, *previous);
        filter.min_normal_dot = .45f;
        // A tangent prediction can land just beneath a curved authored patch.
        filter.backface_tolerance = std::min(.15f * reach, a.frame.scene_mm(.45f));
    } else if (length(hint) > .5f) {
        filter.normal_hint = unit(hint);
        filter.min_normal_dot = .12f;
    }
    const auto hit = project_explicit_scalp(a.scalp, point, reach, filter);
    return hit ? std::optional(hit->pin) : std::nullopt;
}

bool geodesic_detail::open_barrier_crossed(const SourceAnalysis &a, Vec3f from, Vec3f to) {
    if (!a.scalp.is_explicit && (!a.explicit_head || a.explicit_head->closed_oriented))
        return false;
    const auto delta = to - from;
    const auto distance = length(delta);
    if (distance <= 1e-8f)
        return false;
    // Endpoints may be authored contact. The final swept-spline check owns
    // the finite-radius exception and excludes only the matching local patch.
    const auto eps = std::min(distance * .001f, a.frame.scene_mm(.01f));
    return open_head_sheet_intersects(a, from + delta * (eps / distance), to, 0.f) ||
           explicit_scalp_sheet_intersects(a.scalp, from + delta * (eps / distance), to, 0.f);
}

namespace {

// A cap can feed a mounted plait. Do not route a neighboring lock back
// across the raised bank, including during disconnected-island recovery.
bool can_feed(const SourceAnalysis &a, const FlowAndFeatures &f, FaceId from, FaceId to) {
    return !f.relief_lobe(a.faces[from].component) || f.plait_by_face[from] == f.plait_by_face[to];
}

// Low-poly braids may consist of overlapping but disconnected lobes. The
// exterior line field must not jump between them. The interior route can
// cross at a measured contact, including a chain of successive plait lobes.
void connect_core_islands(const SourceAnalysis &a, const FlowAndFeatures &f, std::span<const Vec3f> centers,
                          GeodesicField &g) {
    const auto n = g.upstream.size();
    std::vector<int> island(n, -1);
    std::vector<FaceId> pending;
    int groups = 1; // 0 is the already rooted forest.
    auto visit = [&](FaceId from, auto &&accept) {
        for (int k = 0; k < 3; ++k) {
            const auto edge = a.topology.twin[3 * std::size_t(from) + k];
            if (edge >= 0)
                accept(edge / 3, from);
        }
    };
    for (std::size_t i = 0; i < n; ++i) {
        if (g.upstream[i] >= 0) {
            island[i] = 0;
            continue;
        }
        if (island[i] >= 0 || !active(a, FaceId(i)))
            continue;
        const int group = groups++;
        island[i] = group;
        pending.assign(1, FaceId(i));
        for (std::size_t j = 0; j < pending.size(); ++j)
            visit(pending[j], [&](FaceId to, FaceId) {
                if (g.upstream[to] < 0 && island[to] < 0) {
                    island[to] = group;
                    pending.push_back(to);
                }
            });
    }
    if (groups == 1)
        return;

    const auto r = a.cranial.skull_radius;
    const auto reach = std::min(.34f * r, a.frame.canonical_mm(32));
    const auto width = .5f * reach, inverse = 1.f / width;
    struct Site {
        FaceId face;
        float center_distance;
    };
    std::unordered_map<Cell, std::vector<Site>, CellHash> sites;
    for (const auto &entry : a.exterior_cloud.samples) {
        const auto face = entry.ref.face;
        if (island[face] < 0)
            continue;
        const auto p = centers[face];
        const auto cell = cell_at(p, inverse);
        const auto center = Vec3f{cell.x + .5f, cell.y + .5f, cell.z + .5f} * width;
        const auto distance = length(p - center);
        auto &bucket = sites[cell];
        auto i = std::find_if(bucket.begin(), bucket.end(), [&](Site site) { return island[site.face] == island[face]; });
        if (i == bucket.end())
            bucket.push_back({face, distance});
        else if (std::pair{distance, face} < std::pair{i->center_distance, i->face})
            *i = {face, distance};
    }
    struct Contact {
        FaceId a, b;
        float cost;
    };
    std::map<std::pair<int, int>, Contact> contacts;
    for (const auto &[cell, bucket] : sites)
        for (const auto site : bucket) {
            const auto from = site.face;
            if (island[from] == 0)
                continue;
            for (int z = -2; z <= 2; ++z)
                for (int y = -2; y <= 2; ++y)
                    for (int x = -2; x <= 2; ++x) {
                        const auto it = sites.find({cell.x + x, cell.y + y, cell.z + z});
                        if (it == sites.end())
                            continue;
                        for (const auto other : it->second) {
                            const auto to = other.face;
                            if (island[to] >= island[from] || (island[to] == 0 && !can_feed(a, f, to, from)))
                                continue;
                            const auto p = centers[from], q = centers[to];
                            const auto delta = q - p;
                            const auto d = length(delta);
                            if (d > reach || d < 1e-8f)
                                continue;
                            const auto np = a.faces[from].normal, nq = a.faces[to].normal;
                            // Contacts fit into one local lock or tie. Reject
                            // a front-facing shot out through opposing walls.
                            if (dot(delta, np - nq) > .95f * d && d > .036f * r)
                                continue;
                            const auto cost = d + std::max(0.f, d - .045f * r) * 1.5f;
                            const auto key = std::pair{island[to], island[from]};
                            const auto best = contacts.find(key);
                            if (best != contacts.end() &&
                                std::tuple{cost, to, from} >= std::tuple{best->second.cost, best->second.a, best->second.b})
                                continue;
                            const auto mid_pq = mix(p, q, .5f);
                            if (aperture_zone(a, mid_pq) &&
                                (p.y - a.cranial.head_center.y) * (q.y - a.cranial.head_center.y) < 0.f &&
                                std::abs(p.y - q.y) > .16f * r)
                                continue;
                            if (solid_gap(a, mid_pq) < -.065f * r || crosses_cavity(a, p, q))
                                continue;
                            const auto core_a = inset_core(a, {p, np, {from, center_bary}});
                            const auto core_b = inset_core(a, {q, nq, {to, center_bary}});
                            if (length(core_b - core_a) > reach * 1.35f || !scalp_approach_supported(a, core_a, core_b))
                                continue;
                            contacts.insert_or_assign(key, Contact{to, from, cost});
                        }
                    }
        }
    std::vector<std::vector<Contact>> graph(groups);
    for (const auto &[key, link] : contacts) {
        if (can_feed(a, f, link.a, link.b))
            graph[key.first].push_back(link);
        if (can_feed(a, f, link.b, link.a))
            graph[key.second].push_back({link.b, link.a, link.cost});
    }
    using Step = std::tuple<float, FaceId, FaceId>;
    std::priority_queue<Step, std::vector<Step>, std::greater<>> queue;
    auto push = [&](int group, float distance) {
        for (auto link : graph[group])
            if (g.upstream[link.b] < 0)
                queue.emplace(distance + link.cost, link.a, link.b);
    };
    push(0, 0.f);
    while (!queue.empty()) {
        const auto [cost, from, to] = queue.top();
        queue.pop();
        if (g.upstream[to] >= 0)
            continue;
        const int group = island[to];
        g.upstream[to] = from;
        pending.assign(1, to);
        for (std::size_t j = 0; j < pending.size(); ++j)
            visit(pending[j], [&](FaceId next, FaceId prev) {
                if (island[next] == group && g.upstream[next] < 0) {
                    g.upstream[next] = prev;
                    pending.push_back(next);
                }
            });
        push(group, cost);
    }
}

SurfaceRef area_seed(FaceId f, std::uint32_t seed) {
    const float u = std::sqrt(.003f + .994f * random01(seed)), v = .003f + .994f * random01(seed + 1);
    return {f, {1 - u, u * (1 - v), u * v}};
}
} // namespace

GeodesicField solve_geodesic(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &) {
    const auto n = a.faces.size();
    GeodesicField g;
    g.distance.assign(n, std::numeric_limits<float>::infinity());
    g.upstream.assign(n, invalid_id);
    std::vector<Vec3f> centers(n);
    for (std::size_t i = 0; i < n; ++i)
        centers[i] = position(a, {FaceId(i), center_bary});
    std::unordered_map<FaceId, std::vector<LinkEnd>> links;
    for (std::size_t i = 0; i < f.links.size(); ++i) {
        const auto &l = f.links[i];
        if (!active(a, l.a.face) || !active(a, l.b.face) || !(l.cost > 0))
            continue;
        if (raised_region(a, f, l.a.face) >= 0 || raised_region(a, f, l.b.face) >= 0 ||
            !scalp_approach_supported(a, position(a, l.a), position(a, l.b)))
            continue;
        if (can_feed(a, f, l.a.face, l.b.face))
            links[l.a.face].push_back({l.b.face, int(i)});
        if (can_feed(a, f, l.b.face, l.a.face))
            links[l.b.face].push_back({l.a.face, int(i)});
    }
    std::priority_queue<QueueItem, std::vector<QueueItem>, std::greater<>> q;
    for (std::size_t i = 0; i < f.seeds.size(); ++i) {
        const auto &s = f.seeds[i];
        FaceId face = s.surface.face;
        if (s.kind == SeedKind::crown && active(a, face) && g.distance[face] > 0) {
            const auto region = raised_region(a, f, face);
            if (region >= 0 && f.raised_stems[region] != face)
                continue;
            g.distance[face] = 0;
            g.upstream[face] = face;
            q.emplace(0.f, face);
        }
    }
    auto flood = [&] {
        while (!q.empty()) {
            const auto [dist, face] = q.top();
            q.pop();
            if (dist != g.distance[face])
                continue;
            auto relax = [&](FaceId j, float cost) {
                const float alt =
                    std::max(dist + cost, std::nextafter(dist, std::numeric_limits<float>::infinity()));
                if (alt >= g.distance[j])
                    return;
                g.distance[j] = alt;
                g.upstream[j] = face;
                q.emplace(alt, j);
            };
            const auto region = raised_region(a, f, face);
            for (int k = 0; k < 3; ++k) {
                const auto h = region >= 0 ? a.topology.twin[3 * std::size_t(face) + k] : neighbor(a, f, face, k);
                if (h < 0 || !active(a, h / 3))
                    continue;
                const auto j = h / 3;
                if (g.distance[j] <= dist || (region >= 0 && raised_region(a, f, j) != region))
                    continue;
                auto delta = centers[j] - centers[face];
                float d = length(delta);
                float alignment =
                    std::min(1.f, std::abs(dot(delta, f.flow[face].tangent_axis)) / std::max(d, 1e-20f));
                float weight = region >= 0
                    ? 1.f : 1.f + 1.65f * f.flow[face].coherence * (1 - alignment);
                // Keep feeder paths on the buried bank and prefer forward
                // progress over a return across the visible lobe.
                if (f.relief_lobe(a.faces[face].component)) {
                    const auto axis = f.relief_axes[a.faces[face].component];
                    const auto outward = unit(centers[face] - a.cranial.head_center);
                    weight += 3.f * (std::max(0.f, dot(outward, a.faces[face].normal)) +
                                     std::max(0.f, -dot(unit(delta), axis)));
                }
                // Traveling sideways/upwards on a fringe below the crown is costly.
                if (f.feature_by_face[j] >= 0 && kind(f, f.feature_by_face[j]) == FeatureKind::bang &&
                    centers[j].z < a.cranial.crown_center.z - .2f * a.cranial.skull_radius)
                    weight += 3.f * std::max(0.f, .20f + delta.z / std::max(d, 1e-20f));
                relax(j, std::max(d * weight, 1e-10f));
            }
            if (!links.empty())
                if (auto it = links.find(face); it != links.end())
                    for (const auto &l : it->second)
                        relax(l.other, f.links[l.link].cost);
        }
    };
    flood();
    // Disjoint cut patches may have no crown seed. Find the nearest proximal
    // face within each unreachable connected patch. Only a short measured
    // scalp launch is eligible; never connect opposite sides of the aperture.
    std::vector<std::uint8_t> seen(n);
    std::vector<FaceId> stack;
    for (std::size_t i = 0; i < n; ++i) {
        if (seen[i] || std::isfinite(g.distance[i]) || !active(a, FaceId(i)))
            continue;
        FaceId best = FaceId(i);
        float score = std::numeric_limits<float>::infinity();
        stack.push_back(best);
        seen[i] = 1;
        while (!stack.empty()) {
            const FaceId j = stack.back();
            stack.pop_back();
            auto delta = centers[j] - a.cranial.crown_center;
            float d = dot(delta, delta);
            if (d < score) {
                best = j;
                score = d;
            }
            for (int k = 0; k < 3; ++k) {
                auto h = neighbor(a, f, j, k);
                if (h < 0)
                    continue;
                auto v = h / 3;
                if (!seen[v] && !std::isfinite(g.distance[v])) {
                    seen[v] = 1;
                    stack.push_back(v);
                }
            }
        }
        if (raised_region(a, f, best) >= 0)
            continue;
        const float reach = (a.scalp.is_explicit ? authored_roof_reach : .48f) * a.cranial.skull_radius;
        auto pin = region_pin(a, centers[best], reach);
        if (!pin)
            continue;
        const auto p = scalp_pin_position(a.scalp, *pin);
        if (length(p - centers[best]) > reach || (!scalp_approach_supported(a, p, centers[best]) &&
            !(a.scalp.is_explicit && authored_root_entry_supported(a, *pin, sample(a, {best, center_bary})))))
            continue;
        g.distance[best] = 0;
        g.upstream[best] = best;
        q.emplace(0.f, best);
        flood();
    }
    // A crease cuts the exterior integrator. Inside a continuous shell it can
    // still carry a root route. Extend only into faces the flow flood missed.
    std::queue<FaceId> core_front;
    auto extend = [&](FaceId face) {
        auto reach = [&](FaceId next) {
            if (g.upstream[next] < 0) {
                g.upstream[next] = face;
                core_front.push(next);
            }
        };
        for (int k = 0; k < 3; ++k) {
            const auto edge = a.topology.twin[3 * std::size_t(face) + k];
            if (edge >= 0)
                reach(edge / 3);
        }
        if (const auto it = links.find(face); it != links.end())
            for (auto link : it->second)
                reach(link.other);
    };
    for (std::size_t face = 0; face < n; ++face)
        if (std::isfinite(g.distance[face]))
            extend(FaceId(face));
    while (!core_front.empty()) {
        extend(core_front.front());
        core_front.pop();
    }
    connect_core_islands(a, f, centers, g);
    return g;
}

namespace {
bool lifted_crown(const SourceAnalysis &a, Vec3f p) {
    const float r = a.cranial.skull_radius;
    const auto q = p - a.cranial.head_center;
    const float roof = a.scalp.is_explicit ? a.source_crown_roof_z : a.scalp.bvh.nodes.front().bounds.max.z;
    return p.z > roof + .265f * r && std::hypot(q.x, q.y) < 1.10f * r;
}

// The low end of a curl can be its distal tip. Use measured connectivity
// and distance to the root bed before any height-based cap conditioning.
void orient_from_stem(const SourceAnalysis &a, const GeodesicField &g, std::span<PathSample> path) {
    const float r = a.cranial.skull_radius;
    auto score = [&](const PathSample &p) {
        const auto pin = region_pin(a, p.position, (a.scalp.is_explicit ? authored_roof_reach : .36f) * r, p.outward);
        const auto root = pin ? scalp_pin_position(a.scalp, *pin) : Vec3f{};
        const bool stem = pin && ((length(p.position - root) < .34f * r && scalp_approach_supported(a, root, p.position)) ||
            (a.scalp.is_explicit && authored_root_entry_supported(a, *pin, p)));
        const auto face = p.support.face;
        const float distance = face >= 0 ? g.distance[face] : INFINITY;
        return std::pair{!stem, std::isfinite(distance) ? distance : 8.f * r + length(root - p.position)};
    };
    if (score(path.back()) < score(path.front()))
        std::reverse(path.begin(), path.end());
}
} // namespace

void rectify_directed_flow(const SourceAnalysis &a, FlowAndFeatures &f, const GeodesicField &g,
                           const SolveOptions &o, const MtgNeuralFlowPriorV1 *prior) {
    auto directed = directed_field(a, f, g, o, prior);
    const auto n = a.faces.size();
    const float pitch = a.frame.canonical_mm(3.5f);
    const float crown_floor = a.cranial.head_center.z + .33f * a.cranial.skull_radius;
    std::vector<std::array<int, 3>> cells(n);
    std::vector<FaceId> region(n, invalid_id);
    parallel_ranges(n, o.thread_count, 4096, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            if (f.feature_by_face[i] < 0 || raised_region(a, f, FaceId(i)) >= 0)
                continue;
            const auto type = kind(f, f.feature_by_face[i]);
            if (type == FeatureKind::braid_lobe || type == FeatureKind::updo_coil ||
                type == FeatureKind::ahoge || type == FeatureKind::drill || type == FeatureKind::thin_wisp)
                continue;
            const auto p = position(a, {FaceId(i), center_bary});
            // Dijkstra increases away from the attachment, not toward the
            // tie. Its saddle can reverse whole patches of a gathered cap.
            if (pulled_sheet(a, f, f.feature_by_face[i], p))
                continue;
            cells[i] = {int(std::floor(p.x / pitch)), int(std::floor(p.y / pitch)), int(std::floor(p.z / pitch))};
            region[i] = FaceId(i);
        }
    });
    const auto representative = [&](FaceId i) {
        while (region[i] != i) {
            region[i] = region[region[i]];
            i = region[i];
        }
        return i;
    };
    // A cell may contain multiple layers. Contract only reciprocal uncut
    // edges and keep each connected layer as a separate diffusion node.
    for (FaceId i = 0; i < FaceId(n); ++i) {
        if (region[i] < 0)
            continue;
        for (int k = 0; k < 3; ++k) {
            const auto edge = neighbor(a, f, i, k);
            if (edge < 0)
                continue;
            const auto j = edge / 3;
            if (j < i && region[j] >= 0 && cells[i] == cells[j]) {
                const auto u = representative(i), v = representative(j);
                region[std::max(u, v)] = std::min(u, v);
            }
        }
    }
    struct Node {
        Vec3f tangent{}, normal{}, seed{}, center{}, direction{};
        float potential{}, area{}, certainty{};
    };
    std::vector<Node> nodes;
    std::vector<int> node_for(n, invalid_id);
    std::vector<std::pair<int, int>> edges;
    for (FaceId i = 0; i < FaceId(n); ++i) {
        if (region[i] < 0)
            continue;
        const auto root = representative(i);
        if (root == i) {
            node_for[i] = int(nodes.size());
            nodes.emplace_back();
        } else {
            node_for[i] = node_for[root];
        }
        auto &node = nodes[node_for[i]];
        const auto weight = a.faces[i].twice_area;
        node.tangent = node.tangent + directed[i] * (weight * (.35f + .65f * f.flow[i].coherence));
        node.normal = node.normal + a.faces[i].normal * weight;
        if (std::isfinite(g.distance[i])) {
            node.center = node.center + position(a, {i, center_bary}) * weight;
            node.potential += g.distance[i] * weight;
            node.area += weight;
        }
        for (int k = 0; k < 3; ++k) {
            const auto edge = neighbor(a, f, i, k);
            if (edge >= 0 && edge / 3 < i && node_for[edge / 3] >= 0 && node_for[edge / 3] != node_for[i])
                edges.emplace_back(std::min(node_for[edge / 3], node_for[i]), std::max(node_for[edge / 3], node_for[i]));
        }
    }
    std::sort(edges.begin(), edges.end());
    edges.erase(std::unique(edges.begin(), edges.end()), edges.end());
    for (auto &node : nodes) {
        node.normal = unit(node.normal);
        node.seed = node.tangent = unit(tangent(node.tangent, node.normal));
        if (node.area > 0.f) {
            node.center = node.center * (1.f / node.area);
            node.potential /= node.area;
        }
    }
    // Measure the gradient again on spatially aggregated nodes. Face-level
    // distance differences at a saddle are sensitive to triangle aspect ratio
    // and the individual Dijkstra entry edge.
    struct Gradient { Vec3f vector{}; float variation{}; };
    std::vector<Gradient> gradient(nodes.size());
    for (auto [i, j] : edges) {
        const auto &left = nodes[i], &right = nodes[j];
        if (left.area <= 0.f || right.area <= 0.f || dot(left.normal, right.normal) < .58f)
            continue;
        const auto offset = right.center - left.center;
        const float span = length(offset);
        if (span < .25f * pitch || span > 2.6f * pitch || crosses_part(a, left.center, right.center))
            continue;
        const float slope = std::clamp((right.potential - left.potential) / span, -1.6f, 1.6f);
        const auto step = offset * (slope / span);
        for (auto k : {i, j}) {
            gradient[k].vector = gradient[k].vector + step;
            gradient[k].variation += std::abs(slope);
        }
    }
    const auto skull = a.cranial.skull_radius;
    for (std::size_t i = 0; i < nodes.size(); ++i) {
        auto &node = nodes[i];
        const auto q = node.center - a.cranial.head_center;
        if (q.z < .38f * skull || q.z > 1.38f * skull || std::hypot(q.x, q.y) > 1.44f * skull)
            continue;
        const auto step = tangent(gradient[i].vector, node.normal);
        const float strength = length(step) / std::max(.3f, gradient[i].variation);
        if (strength < .29f)
            continue;
        const auto heading = unit(step);
        const float agree = dot(node.seed, heading);
        // The bank launch at the part and saddle remains authored. Across
        // the rest of a crown patch, replace transverse islands when the
        // gradient away from the root has a coherent direction.
        const float bank = smooth((std::abs(a.parting.distance(node.center)) - 12.f * a.frame.canonical_mm(1)) /
                                  (23.f * a.frame.canonical_mm(1)));
        node.direction = heading;
        node.certainty = bank * smooth((strength - .29f) / .43f);
        const float blend = node.certainty * (.28f + .52f * (1.f - std::abs(agree)));
        if (agree < -.22f && node.certainty > .52f)
            node.seed = node.seed * -1.f;
        node.seed = node.tangent = unit(mix(node.seed, heading, blend));
    }
    std::vector<Vec3f> next(nodes.size());
    for (int pass = 0; pass < 6; ++pass) {
        for (std::size_t i = 0; i < nodes.size(); ++i)
            next[i] = nodes[i].tangent + nodes[i].seed * (.45f + .38f * nodes[i].certainty);
        for (auto [i, j] : edges) {
            const auto &left = nodes[i], &right = nodes[j];
            const auto u = left.tangent, v = right.tangent;
            const float facing = dot(left.normal, right.normal);
            if (facing <= .48f)
                continue;
            // The shortest rotation between the two normals transports the
            // tangent while keeping the bend of its source sheet.
            const auto rotation = (left.normal + right.normal) * (1.f / (1.f + facing));
            const auto to_left = v - rotation * dot(v, left.normal);
            const auto to_right = u - rotation * dot(u, right.normal);
            if (dot(u, to_left) > -.28f) {
                next[i] = next[i] + to_left;
                next[j] = next[j] + to_right;
            }
        }
        for (std::size_t i = 0; i < nodes.size(); ++i)
            nodes[i].tangent = unit(tangent(next[i], nodes[i].normal));
    }
    parallel_ranges(n, o.thread_count, 4096, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            auto axis = directed[i];
            if (node_for[i] >= 0) {
                const auto &node = nodes[node_for[i]];
                const auto laminar = unit(tangent(node.tangent, a.faces[i].normal));
                if (length(laminar) > .5f) {
                    const auto p = position(a, {FaceId(i), center_bary});
                    // Regular shafts get the same physical footprint. Keep
                    // more of the local direction on the layered curl walls.
                    const float crown = smooth((p.z - crown_floor + .09f * a.cranial.skull_radius) /
                                               (.18f * a.cranial.skull_radius));
                    const float mix_weight = std::lerp(.51f, .76f, crown);
                    if (node.certainty > .57f && dot(laminar, node.direction) > .64f && dot(axis, laminar) < -.28f)
                        axis = axis * -1.f;
                    const auto coherence = dot(axis, laminar);
                    axis = unit(mix(axis, laminar, coherence > -.4f ? mix_weight : .36f));
                }
            }
            // The crown patch smoother can orient its aggregate by the potential.
            // Do not let that undo a confident, directed face prediction.
            if (prior && node_for[i] >= 0) {
                const auto d = neural_tangent(*prior, i, a.faces[i].normal);
                if (dot(axis, d) < 0.f)
                    axis = axis * -1.f;
            }
            f.flow[i].tangent_axis = axis;
        }
    });
}

namespace {
using SectionEdges = std::vector<std::array<Vec3f, 2>>;

// Level sets of distance from a stem can contain several disjoint lobes. A
// perpendicular cut follows the connected section nearest the previous one.
// Preserve the cut edges as well as its center for ribbon cross sections.
struct RaisedSection {
    Vec3f center{};
    SectionEdges edges;
};

RaisedSection raised_section(const SourceAnalysis &a, std::span<const FaceId> faces, Vec3f p, Vec3f tangent) {
    struct Segment {
        FaceId face;
        Vec3f a, b;
        std::array<int, 2> edge;
        bool seen{};
    };
    const float reach = .30f * a.cranial.skull_radius;
    std::vector<Segment> cuts;
    for (const auto face : faces) {
        const auto &tri = a.mesh.triangles[face];
        const std::array<Vec3f, 3> v{a.mesh.vertices[tri[0]] - p, a.mesh.vertices[tri[1]] - p, a.mesh.vertices[tri[2]] - p};
        std::array<Vec3f, 2> ends{};
        std::array<int, 2> edges{};
        unsigned count = 0;
        for (int k = 0; k < 3; ++k) {
            const int i = (k + 1) % 3, j = (k + 2) % 3;
            const float x = dot(v[i], tangent), y = dot(v[j], tangent);
            if ((x < 0.f) != (y < 0.f)) {
                ends[count] = mix(v[i], v[j], x / (x - y));
                edges[count++] = k;
            }
        }
        if (count == 2 && std::max(length(ends[0]), length(ends[1])) < reach &&
            length(ends[0] - ends[1]) > 1e-7f)
            cuts.push_back({face, ends[0], ends[1], edges});
    }
    RaisedSection section;
    std::vector<std::size_t> group;
    float best = INFINITY;
    for (std::size_t i = 0; i < cuts.size(); ++i) {
        if (cuts[i].seen)
            continue;
        group.assign(1, i);
        cuts[i].seen = true;
        Vec3f mean{};
        float perimeter = 0.f;
        for (std::size_t j = 0; j < group.size(); ++j) {
            const auto &e = cuts[group[j]];
            const float w = length(e.a - e.b);
            mean = mean + (e.a + e.b) * (.5f * w);
            perimeter += w;
            for (int k : e.edge) {
                const auto twin = a.topology.twin[3 * std::size_t(e.face) + k];
                if (twin < 0)
                    continue;
                const auto it = std::lower_bound(cuts.begin(), cuts.end(), FaceId(twin / 3),
                    [](const Segment &seg, FaceId f) { return seg.face < f; });
                if (it != cuts.end() && it->face == twin / 3 && !it->seen) {
                    it->seen = true;
                    group.push_back(std::size_t(it - cuts.begin()));
                }
            }
        }
        mean = mean * (1.f / perimeter);
        const float cost = length(mean) + .035f * reach * reach / std::max(perimeter, .06f * reach);
        if (cost >= best)
            continue;
        best = cost;
        section.center = p + mean;
        section.edges.clear();
        for (const auto j : group)
            section.edges.push_back({cuts[j].a, cuts[j].b});
    }
    return section;
}

std::vector<PathSample> walk_raised_sections(const SourceAnalysis &a, std::span<const FaceId> faces,
                                             FaceId stem, float spacing) {
    const float r = a.cranial.skull_radius;
    auto start = sample(a, {stem, center_bary});
    const auto component = a.faces[stem].component;
    const auto launch = unit(mix(unit(start.position - a.cranial.head_center), {0.f, 0.f, 1.f}, .75f));
    auto heading = launch;
    // The anchor lies on the skin. Center the initial section before
    // measuring the continuation of the medial rail.
    const auto first = raised_section(a, faces, start.position + launch * spacing, launch);
    if (!first.edges.empty() && length(first.center - start.position) < .20f * r) {
        if (const auto wall = nearest_exterior(a, first.center, .13f * r, {{}, -1.f, component}))
            start = {first.center, wall->normal, wall->ref};
    }
    std::vector<PathSample> rail{start};
    float arc = 0.f;
    while (arc < 2.3f * r) {
        const auto p = rail.back().position;
        auto cut = raised_section(a, faces, p + heading * spacing, heading);
        if (cut.edges.empty() || length(cut.center - p) > 3.3f * spacing)
            break;
        const auto wall = nearest_exterior(a, cut.center, .13f * r, {{}, -1.f, component});
        if (!wall)
            break;
        const auto q = cut.center;
        const auto chord = q - p;
        if (rail.size() > 9 && std::any_of(rail.begin(), rail.end() - 8, [&](const PathSample &e) {
                return length(e.position - q) < 1.2f * spacing;
            }))
            break;
        rail.push_back({q, wall->normal, wall->ref});
        arc += length(chord);
        const auto tail = rail[rail.size() - std::min<std::size_t>(rail.size(), 4)].position;
        const auto course = unit(q - tail);
        heading = unit(mix(heading, course, .63f));
    }
    if (rail.size() > 2) {
        // The final cut may miss the last tapered section. Continue only
        // into the adjacent tip, with no chord across an empty section.
        auto &last = rail.back();
        const auto direction = unit(last.position - rail[rail.size() - 2].position);
        if (const auto hit = ray_cast(a.mesh, a.exterior_bvh, last.position, direction, 2.2f * spacing);
            hit && a.faces[hit->ref.face].component == component && hit->distance > .4f * spacing)
            rail.push_back({hit->position, hit->normal, hit->ref});
    }
    return rail;
}

// A two-sided trace may start at the blind end of a hanging tube. Once
// rooted, such a rail traverses the tube inland and then doubles back on
// its skin. Order it *before* selecting its scalp channel and depth samples.
// A sustained retreat from an interior maximum is the opposite arm; keep
// the outermost station, not the end of the return. A hooked free tip can
// turn in height without coming back along the shaft.
void orient_hanging_rail(const SourceAnalysis &a, const FlowAndFeatures &f, FeatureId feature,
                         std::vector<PathSample> &path) {
    const auto type = kind(f, feature);
    if (path.size() < 3 || type == FeatureKind::ahoge || type == FeatureKind::updo_coil ||
        type == FeatureKind::decorative_curl)
        return;
    const float r = a.cranial.skull_radius;
    const auto head = a.cranial.head_center;
    const auto reach = [&](const PathSample &q) { return length(q.position - head); };
    const auto up = unit(a.cranial.crown_center - head);
    const auto peak = std::ranges::max_element(path, {}, reach);
    const auto face = peak->support.face;
    // Retained graph rails have their own section order. Supplementary
    // face ownership must not change the reach threshold for those rails.
    const bool plait = !f.retain_braid_graph && face >= 0 && !f.plait_by_face.empty() && f.plait_by_face[face] >= 0;
    const float extent = reach(*peak);
    if ((!plait && type == FeatureKind::drill) || extent < (plait ? 1.30f : 1.55f) * r ||
        dot(peak->position - head, up) > 0.f || (f.has_updo_bun && length(peak->position - f.updo_center) < f.updo_coil_reach))
        return;
    const float loss = (plait ? .18f : .34f) * r;
    auto distal = peak;
    if (reach(path.front()) - reach(path.back()) > .55f * loss &&
        dot(path.back().position - path.front().position, up) > 0.f) {
        distal = path.begin() + (path.end() - peak - 1);
        std::reverse(path.begin(), path.end());
    }
    if (distal - path.begin() >= 2 && extent - reach(path.back()) > loss &&
        dot(path.back().position - distal->position, up) > (plait ? .5f : 1.f) * loss &&
        (plait || dot(unit(distal->position - path.front().position),
                      unit(path.back().position - distal->position)) < -.65f))
        path.erase(distal + 1, path.end());
}
} // namespace

TraceSet trace_geodesic_paths(const SourceAnalysis &a, const FlowAndFeatures &f, const GeodesicField &g,
                              const SolveOptions &o, std::optional<std::uint32_t> legacy_render_budget) {
    const bool dense = a.faces.size() >= 500000;
    const std::uint32_t cap = o.flow_precision == MTG_FLOW_COARSE ? 3600u : dense ? 14800u : 9400u;
    const auto count = legacy_render_budget ? std::min(cap, std::max(1u, *legacy_render_budget / 5u)) : cap;
    const float radius = a.cranial.skull_radius;
    std::vector<Vec3f> field(f.flow.size());
    parallel_ranges(field.size(), o.thread_count, 4096, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i)
            field[i] = f.flow[i].tangent_axis;
    });
    const auto limits = exterior_lane_limits(a);
    std::vector<FaceId> faces;
    std::vector<double> area;
    faces.reserve(a.faces.size());
    area.reserve(a.faces.size());
    double total = 0;
    for (std::size_t i = 0; i < a.faces.size(); ++i) {
        if (f.feature_by_face[i] < 0)
            continue;
        total += a.faces[i].twice_area;
        faces.push_back(FaceId(i));
        area.push_back(total);
    }
    if (faces.empty())
        return {};

    auto stratified = [&](std::uint32_t n, std::uint32_t salt) {
        std::vector<SurfaceRef> samples;
        samples.reserve(n);
        // Locks and coverage refills have hard caps. Visiting a face-ordered
        // prefix can spend both budgets on one bank of a split groom. Walk the
        // same area strata in golden-ratio steps, coprime to n for full coverage.
        std::uint32_t stride = 1;
        if (legacy_render_budget && a.parting.split() && a.source_fitted_bed()) {
            stride = std::uint32_t(std::lround(n / std::numbers::phi));
            while (std::gcd(stride, n) != 1)
                --stride;
        }
        for (std::uint32_t row = 0; samples.size() < n; row = (row + stride) % n) {
            const auto key = hash32(row ^ o.seed ^ salt);
            double q = (double(row) + random01(key)) * total / n;
            auto i = std::min<std::size_t>(area.size() - 1, std::upper_bound(area.begin(), area.end(), q) - area.begin());
            samples.push_back(area_seed(faces[i], key + 1));
        }
        return samples;
    };

    TraceSet result;
    auto integrate = [&](const std::vector<SurfaceRef> &seeds) {
        std::vector<std::vector<PathSample>> paths(seeds.size());
        parallel_ranges(seeds.size(), o.thread_count, 24, [&](auto first, auto last) {
            for (auto i = first; i < last; ++i) {
                const auto seed = seeds[i];
                if (raised_region(a, f, seed.face) >= 0)
                    continue; // This component is emitted only on its longitudinal rail.
                const auto p = position(a, seed);
                const auto rel = p - a.cranial.head_center;
                const auto type = kind(f, f.feature_by_face[seed.face]);
                const bool long_lock = rel.z < -.48f * radius && std::abs(rel.y) > .55f * radius;
                const float variation = random01(hash32(std::uint32_t(i) ^ std::uint32_t(seed.face)));
                const bool short_feature = type == FeatureKind::bang || type == FeatureKind::cheek_petal ||
                                           type == FeatureKind::ahoge;
                const float upstream = radius * (short_feature ? 1.35f : long_lock ? 5.3f : 3.0f);
                const float downstream = radius * (short_feature ? .86f : long_lock ? 4.4f : 2.85f) *
                                         (.84f + .16f * variation);
                const bool relief = f.relief_lobe(a.faces[seed.face].component);
                const bool axial = !relief && !short_feature && !f.has_updo_bun &&
                    (long_lock || (rel.z < -.20f * radius && g.distance[seed.face] > .75f * radius));
                auto back = trace_arm(a, f, g, field, seed, -1, upstream, axial);
                auto ahead = trace_arm(a, f, g, field, seed, 1, downstream, axial);
                auto &path = paths[i];
                path.reserve(back.size() + ahead.size() - 1);
                path.insert(path.end(), back.rbegin(), back.rend());
                path.insert(path.end(), ahead.begin() + 1, ahead.end());
                if (relief) {
                    if (path.size() < 3 || Arc(path).s.back() < .12f * radius)
                        path.clear();
                    continue;
                }
                const bool lifted = type == FeatureKind::ahoge || std::any_of(path.begin(), path.end(),
                    [&](const PathSample &q) { return lifted_crown(a, q.position); });
                if (lifted) {
                    orient_from_stem(a, g, path);
                    const float extent = Arc(path).s.back();
                    const float rise = std::max_element(path.begin(), path.end(), [](const auto &l, const auto &r) {
                        return l.position.z < r.position.z;
                    })->position.z - path.front().position.z;
                    if (extent < .30f * radius || rise < .10f * radius) {
                        path.clear();
                        continue;
                    }
                } else if (!allows_ascending_tip(a, f, f.feature_by_face[seed.face], p)) {
                    const auto range = exterior_lane_range(limits, std::span<const PathSample>(path));
                    path.resize(range.first + range.count);
                    path.erase(path.begin(), path.begin() + range.first);
                    if (range.reverse)
                        std::reverse(path.begin(), path.end());
                }
                if (!lifted)
                    orient_hanging_rail(a, f, f.feature_by_face[seed.face], path);
                if (path.size() < 2 || Arc(path).s.back() < radius * (type == FeatureKind::thin_wisp ? .009f : .014f))
                    path.clear();
            }
        });
        for (std::size_t i = 0; i < paths.size(); ++i) {
            auto &path = paths[i];
            if (path.empty())
                continue;
            const auto face = seeds[i].face;
            if (result.samples.size() + path.size() > INT32_MAX)
                throw SolveError(MTG_LIMIT_EXCEEDED, "Trace sample limit exceeded");
            result.paths.push_back({{std::uint32_t(result.samples.size()), std::uint32_t(path.size())},
                                    f.feature_by_face[face], a.faces[face].component});
            result.samples.insert(result.samples.end(), path.begin(), path.end());
        }
    };

    auto seeds = stratified(count, 0x1bc7fa31u);
    // Narrow extremities can have too little area for a uniform draw.
    for (const auto &reg : f.features) {
        if (seeds.size() >= count + count / 6)
            break;
        if (reg.representative < 0 || reg.kind == FeatureKind::sheet || reg.kind == FeatureKind::posterior)
            continue;
        const auto extent = reg.bounds.max - reg.bounds.min;
        if (length(extent) > .09f * radius)
            seeds.push_back({reg.representative, center_bary});
    }
    for (const auto &knot : a.bang_rim.knots) {
        const auto hit = nearest_exterior(a, {knot.x, knot.y, knot.z}, .021f * radius,
                                          SurfaceFilter{{1, 0, 0}, .16f});
        if (hit)
            seeds.push_back(hit->ref);
    }
    integrate(seeds);

    // Parallel sheets may have nearly identical normals and still need their
    // own seeds. Keep a component key and separate parallel depth bands even
    // on a single folded component. Tangential motion stays in the same band.
    const float inverse = 1 / (.037f * radius);
    const float band = .38f / inverse;
    struct Mark { Vec3f position, normal; unsigned count; };
    std::unordered_multimap<CoverageCell, Mark, CoverageCellHash> coverage;
    auto mark = [&](const PathSample &p, bool insert) {
        const CoverageCell key{cell_at(p.position, inverse), a.faces[p.support.face].component};
        auto [it, end] = coverage.equal_range(key);
        auto best = end;
        float gap = band;
        for (; it != end; ++it) {
            const auto &m = it->second;
            const auto delta = p.position - m.position;
            const float depth = std::max(std::abs(dot(delta, m.normal)), std::abs(dot(delta, p.outward)));
            if (dot(m.normal, p.outward) > .58f && depth < gap) {
                best = it;
                gap = depth;
            }
        }
        if (best != end) {
            if (insert)
                ++best->second.count;
            return best->second.count;
        }
        if (insert)
            coverage.emplace(key, Mark{p.position, p.outward, 1});
        return 0u;
    };
    for (const auto &path : result.paths) {
        const auto last = path.samples.first + path.samples.count;
        for (auto j = path.samples.first; j < last; ++j)
            mark(result.samples[j], true);
    }
    std::vector<SurfaceRef> refill;
    const auto refill_cap = f.has_updo_bun ? (count * 3u) / 4u : count / 2u;
    for (const auto &r : stratified(count * 3u, 0x53f4a871u)) {
        if (refill.size() >= refill_cap)
            break;
        auto p = sample(a, r);
        const auto feat = kind(f, f.feature_by_face[r.face]);
        const unsigned min_cov =
            (f.has_updo_bun && (feat == FeatureKind::sheet || feat == FeatureKind::posterior)) ? 3u : 2u;
        const unsigned local = mark(p, false);
        if (local >= min_cov)
            continue;
        const float offset = .002f * radius;
        if (const auto above = ray_cast(a.mesh, a.exterior_bvh, p.position + p.outward * offset,
                                        p.outward, 2.6f * radius, r.face)) {
            const float sy = std::copysign(1.f, p.position.y - a.cranial.head_center.y);
            Vec3f side{0, .8f * sy, .20f};
            auto oblique = unit(p.outward + side);
            auto rear_lat = unit(p.outward * .45f + Vec3f{-.35f, .92f * sy, 0.f});
            // Allow one seed in an empty band under a nearby, aligned
            // component. Opposing and deep enclosed walls still need visibility.
            const auto &cover = a.faces[above->ref.face];
            const bool overlapping_sheet = !local && above->distance < .075f * radius &&
                cover.component != a.faces[r.face].component && dot(cover.normal, p.outward) > .58f;
            if (!overlapping_sheet &&
                ray_cast(a.mesh, a.exterior_bvh, p.position + oblique * offset, oblique, 2.6f * radius, r.face) &&
                ray_cast(a.mesh, a.exterior_bvh, p.position + rear_lat * offset, rear_lat, 2.6f * radius, r.face))
                continue;
        }
        refill.push_back(r);
        mark(p, true);
    }
    auto initial = result.paths.size();
    integrate(refill);
    result.refill_paths = std::uint32_t(result.paths.size() - initial);
    // Area-weighted sections of a single stem geodesic form one full rail
    // through a raised lock. Only faces in that welded component participate.
    struct Section { Vec3f centroid{}; float weight{}; };
    std::vector<std::vector<Section>> sections(f.raised_stems.size());
    std::vector<std::vector<FaceId>> raised_faces(f.raised_stems.size());
    const float spacing = .023f * radius;
    for (FaceId i = 0; i < FaceId(a.faces.size()); ++i) {
        const auto &face = a.faces[i];
        const auto region = raised_region(a, f, i);
        if (!active(a, i) || region < 0 || !std::isfinite(g.distance[i]))
            continue;
        auto &part = sections[region];
        raised_faces[region].push_back(i);
        const auto section = std::min<std::size_t>(511, std::size_t(g.distance[i] / spacing));
        if (part.size() <= section)
            part.resize(section + 1);
        auto &q = part[section];
        q.centroid = q.centroid + position(a, {i, center_bary}) * face.twice_area;
        q.weight += face.twice_area;
    }
    for (std::int32_t region = 0; region < std::int32_t(sections.size()); ++region) {
        const auto &part = sections[region];
        if (part.size() < 5)
            continue;
        const auto stem = f.raised_stems[region];
        const auto component = a.faces[stem].component;
        std::vector<PathSample> rail{sample(a, {stem, center_bary})};
        for (int j = 0; j < int(part.size()); ++j) {
            Vec3f mean{};
            float weight = 0.f;
            // Smooth across neighboring geodesic stations to suppress
            // the side changes introduced by the triangulated tube bands.
            for (int k = std::max(0, j - 4); k <= std::min(int(part.size()) - 1, j + 4); ++k) {
                const float w = float(5 - std::abs(k - j));
                mean = mean + part[k].centroid * w;
                weight += part[k].weight * w;
            }
            if (weight <= 0.f)
                continue;
            const auto p = mean * (1.f / weight);
            const auto support = nearest_exterior(a, p, .065f * radius, {{}, -1.f, component});
            if (!support || length(p - rail.back().position) < .7f * spacing)
                continue;
            const auto &last = rail.back();
            const float reach = a.frame.canonical_mm(4.1f);
            if (!source_span_supported(a, last.position, p, reach, component))
                continue;
            rail.push_back({p, support->normal, support->ref});
        }
        const bool discontinuous = std::adjacent_find(rail.begin(), rail.end(), [&](const PathSample &p, const PathSample &q) {
            return length(q.position - p.position) > 3.5f * spacing;
        }) != rail.end();
        auto connected = walk_raised_sections(a, raised_faces[region], stem, .86f * spacing);
        if (connected.size() >= 5) {
            const float walked = Arc(connected).s.back();
            const float bucketed = Arc(rail).s.back();
            if (discontinuous || rail.size() < 5 || (walked >= .76f * bucketed && walked <= 1.42f * bucketed))
                rail.swap(connected);
        }
        // Fair the medial curve over a physical window. Consecutive plane
        // cuts can change apparent width abruptly at a triangulated apex.
        const auto measured = rail;
        const float reach = a.frame.canonical_mm(4.1f);
        const float window = a.frame.canonical_mm(11.f);
        for (int pass = 0; pass < 4; ++pass) {
            const auto copy = rail;
            const Arc arc(copy);
            for (std::size_t j = 1; j + 1 < rail.size(); ++j) {
                const float station = arc.s[j];
                const float span = std::min({window, station, arc.s.back() - station});
                const auto center = mix(arc.at(copy, (station - span) / arc.s.back()).position,
                                        arc.at(copy, (station + span) / arc.s.back()).position, .5f);
                const auto p = mix(copy[j].position, center, .58f);
                if (length(p - measured[j].position) < .83f * reach &&
                    source_span_supported(a, rail[j - 1].position, p, reach, component) &&
                    source_span_supported(a, p, rail[j + 1].position, reach, component))
                    rail[j].position = p;
            }
        }
        if (rail.size() < 5)
            continue;
        result.paths.push_back({{std::uint32_t(result.samples.size()), std::uint32_t(rail.size())},
                                f.feature_by_face[stem], component, region});
        result.samples.insert(result.samples.end(), rail.begin(), rail.end());
    }
    return result;
}

Vec3f transport_section(Vec3f vector, Vec3f from, Vec3f to) {
    const auto axis = cross(from, to);
    const float cosine = dot(from, to);
    if (cosine < -.999f)
        return unit(vector - to * dot(vector, to));
    return unit(vector + cross(axis, vector) + cross(axis, cross(axis, vector)) * (1.f / (1.f + cosine)));
}

Vec3f StreamFrame::coordinates(Vec3f v) const { return {dot(v, normal), dot(v, binormal), dot(v, tangent)}; }
Vec3f StreamFrame::offset(Vec3f v) const { return normal * v.x + binormal * v.y + tangent * v.z; }

Vec3f PlumeSection::offset(float width_u, float depth_u) const {
    const float station = width_u * float(slices - 1);
    const auto i = std::min(std::size_t(station), slices - 2);
    const float u = station - float(i);
    const float low = std::lerp(depth[i].x, depth[i + 1].x, u);
    const float high = std::lerp(depth[i].y, depth[i + 1].y, u);
    return axis * std::lerp(left, right, width_u) + cross(tangent, axis) * std::lerp(low, high, depth_u);
}

namespace {
using Lane = StructuralLane;

std::vector<StreamSection> stream_sections(const Lane &lane) {
    std::vector<StreamSection> sections;
    sections.reserve(lane.points.size());
    for (std::size_t i = 0; i < lane.points.size(); ++i) {
        const auto &p = lane.points[i];
        const auto tangent = unit(lane.points[std::min(i + 1, lane.points.size() - 1)].position -
                                  lane.points[i > 0 ? i - 1 : i].position);
        const auto side = unit(cross(p.outward, tangent));
        const auto seed = length(side) > .1f ? side : unit(cross(
            std::abs(tangent.z) < .8f ? Vec3f{0, 0, 1} : Vec3f{1, 0, 0}, tangent));
        const auto normal = i == 0 ? unit(cross(tangent, seed)) :
                            transport_section(sections.back().frame.normal, sections.back().frame.tangent, tangent);
        const StreamFrame frame{normal, unit(cross(tangent, normal)), tangent};
        sections.push_back({frame, frame.coordinates(p.outward), frame.coordinates(side)});
    }
    return sections;
}

// A plane cut of the stem's own geodesic neighborhood. The axial band
// disambiguates nearby turns of the same component, including open hooks.
SectionEdges cut_plume_section(const SourceAnalysis &a, const GeodesicField &g, const PathSample &p,
                               Vec3f tangent, std::span<const FaceId> faces) {
    const float station = g.distance[p.support.face];
    const float reach = .42f * a.cranial.skull_radius;
    std::vector<FaceId> local;
    for (auto face : faces)
        if (std::abs(g.distance[face] - station) <= reach)
            local.push_back(face);
    return raised_section(a, local, p.position, tangent).edges;
}

PlumeEnvelope measure_plume(const SourceAnalysis &a, const GeodesicField &g, const Lane &lane,
                            std::span<const StreamSection> frames, std::span<const FaceId> faces,
                            bool retain_measured_cuts) {
    PlumeEnvelope plume;
    const auto n = lane.points.size();
    if (n < 3)
        return plume;
    std::vector<SectionEdges> cuts(n);
    std::vector<Vec2f> principal_line(n);
    float strength_max = 0.f;
    float angle = 0.f;
    for (std::size_t j = 0; j < n; ++j) {
        const auto &frame = frames[j].frame;
        auto &edges = cuts[j] = cut_plume_section(a, g, lane.points[j], frame.tangent, faces);
        // The doubled angle of the principal line has no sign ambiguity in
        // the transported basis. Its weight vanishes for round sections.
        Vec2f mean{};
        float mass = 0.f, xx = 0.f, yy = 0.f, xy = 0.f;
        for (const auto &edge : edges) {
            const float weight = .5f * length(edge[1] - edge[0]);
            for (const auto end : edge) {
                const auto q = frame.coordinates(end);
                mean.x += q.x * weight;
                mean.y += q.y * weight;
                xx += q.x * q.x * weight;
                yy += q.y * q.y * weight;
                xy += q.x * q.y * weight;
                mass += weight;
            }
        }
        if (mass <= 0.f)
            continue;
        const float diff = (xx - yy - (mean.x * mean.x - mean.y * mean.y) / mass) / mass;
        const float shear = 2.f * (xy - mean.x * mean.y / mass) / mass;
        principal_line[j] = {diff, shear};
        strength_max = std::max(strength_max, std::hypot(diff, shear));
    }
    if (strength_max <= 0.f)
        return plume;
    const auto first_shape = std::find_if(principal_line.begin(), principal_line.end(), [&](Vec2f q) {
        return std::hypot(q.x, q.y) > .012f * strength_max;
    });
    angle = .5f * std::atan2(first_shape->y, first_shape->x);
    plume.stations.resize(n);
    if (retain_measured_cuts)
        plume.measured.resize(n);
    std::vector<bool> measured(n);
    for (std::size_t j = 0; j < n; ++j) {
        const auto &frame = frames[j].frame;
        auto &section = plume.stations[j];
        section.tangent = frame.tangent;
        const auto &previous = principal_line[j ? j - 1 : j];
        const auto &current = principal_line[j];
        const auto &next = principal_line[std::min(j + 1, n - 1)];
        const Vec2f line{previous.x + 4.f * current.x + next.x, previous.y + 4.f * current.y + next.y};
        if (std::hypot(line.x, line.y) > .02f * strength_max) {
            const float measured_angle = .5f * std::atan2(line.y, line.x);
            const float change = std::remainder(measured_angle - angle, std::numbers::pi_v<float>);
            angle += std::clamp(change, -.32f, .32f);
        }
        section.axis = unit(frame.normal * std::cos(angle) + frame.binormal * std::sin(angle));
        if (j && dot(section.axis, plume.stations[j - 1].axis) <= 0.f) {
            const auto &last = plume.stations[j - 1];
            section.axis = transport_section(last.axis, last.tangent, section.tangent);
        }
        const auto normal = cross(section.tangent, section.axis);
        if (cuts[j].empty())
            continue;
        std::vector<std::array<Vec2f, 2>> projected;
        projected.reserve(cuts[j].size());
        section.left = INFINITY;
        section.right = -INFINITY;
        for (const auto &edge : cuts[j]) {
            auto &e = projected.emplace_back();
            for (int k = 0; k < 2; ++k) {
                e[k] = {dot(edge[k], section.axis), dot(edge[k], normal)};
                section.left = std::min(section.left, e[k].x);
                section.right = std::max(section.right, e[k].x);
            }
        }
        std::array<bool, PlumeSection::slices> has_depth{};
        std::uint32_t paired_depth_mask{};
        const float depth_epsilon = a.frame.canonical_mm(.05f);
        for (std::size_t k = 0; k < section.slices; ++k) {
            const float x = std::lerp(section.left, section.right, float(k) / float(section.slices - 1));
            float low = INFINITY, high = -INFINITY;
            std::array<float, 3> crossings{};
            std::size_t crossing_count = 0;
            auto record_crossing = [&](float y) {
                if (retain_measured_cuts && crossing_count < crossings.size() &&
                    std::none_of(crossings.begin(), crossings.begin() + crossing_count,
                                 [&](float previous) { return std::abs(previous - y) <= depth_epsilon; }))
                    crossings[crossing_count++] = y;
            };
            for (const auto &e : projected) {
                const auto &left = e[0].x <= e[1].x ? e[0] : e[1];
                const auto &right = e[0].x <= e[1].x ? e[1] : e[0];
                if (x < left.x || x > right.x)
                    continue;
                if (right.x - left.x < 1e-8f) {
                    low = std::min({low, left.y, right.y});
                    high = std::max({high, left.y, right.y});
                    record_crossing(left.y);
                    record_crossing(right.y);
                } else {
                    const auto y = std::lerp(left.y, right.y, (x - left.x) / (right.x - left.x));
                    low = std::min(low, y);
                    high = std::max(high, y);
                    record_crossing(y);
                }
            }
            if (low <= high) {
                section.depth[k] = {low, high};
                has_depth[k] = true;
                // Three or more distinct intersections can span a gap or a
                // neighboring lobe. The legacy extrema cannot certify that slice.
                if (crossing_count == 2)
                    paired_depth_mask |= std::uint32_t(1) << k;
            }
        }
        if (retain_measured_cuts) {
            auto &evidence = plume.measured[j];
            evidence.cut = section;
            evidence.lateral_observed = section.left < section.right;
            evidence.paired_depth_mask = paired_depth_mask;
        }
        // An open scan can have missing depth witnesses. Interpolate between
        // measured slices instead of pulling the fibers into the rail.
        std::size_t left = 0;
        for (std::size_t right = 1; right < section.slices; ++right) {
            if (!has_depth[right])
                continue;
            for (auto k = left + 1; k < right; ++k) {
                const float t = float(k - left) / float(right - left);
                section.depth[k] = {std::lerp(section.depth[left].x, section.depth[right].x, t),
                                    std::lerp(section.depth[left].y, section.depth[right].y, t)};
            }
            left = right;
        }
        measured[j] = true;
        plume.widest = std::max(plume.widest, section.right - section.left);
    }
    // Fair measured coordinates along the rail in the shared Bishop frame.
    // The distal end stays the measured edge, with no width floor or finish ramp.
    // A missing cut at an open end decays to the path endpoint.
    const auto raw = plume.stations;
    for (std::size_t j = 0; j < n; ++j) {
        auto &section = plume.stations[j];
        PlumeSection average{};
        float mass = 0.f;
        const auto first = j ? j - 1 : 0;
        const auto last = std::min(n - 1, j + 1);
        for (auto k = first; k <= last; ++k) {
            if (!measured[k])
                continue;
            if (k != j && (j == n - 1 || (measured[j] && k == n - 1) || dot(section.axis, raw[k].axis) < .90f))
                continue;
            const float w = k == j ? 4.f : 1.f;
            average.left += raw[k].left * w;
            average.right += raw[k].right * w;
            for (std::size_t i = 0; i < section.slices; ++i) {
                average.depth[i].x += raw[k].depth[i].x * w;
                average.depth[i].y += raw[k].depth[i].y * w;
            }
            mass += w;
        }
        if (mass > 0.f) {
            section.left = average.left / mass;
            section.right = average.right / mass;
            for (std::size_t k = 0; k < section.slices; ++k)
                section.depth[k] = {average.depth[k].x / mass, average.depth[k].y / mass};
        }
    }
    const auto &points = lane.points;
    const Arc arc(points);
    const auto apex = std::size_t(std::max_element(points.begin(), points.end(), [](const PathSample &p, const PathSample &q) {
        return p.position.z < q.position.z;
    }) - points.begin());
    const float full = arc.s.back();
    const float r = a.cranial.skull_radius;
    if (full > 0.f && full < 1.67f * r && apex >= 2 && apex + 1 < n) {
        const float peak = arc.s[apex];
        const auto before = arc.at(points, (peak - 12.f * a.frame.canonical_mm(1.f)) / full).position;
        const auto after = arc.at(points, (peak + 12.f * a.frame.canonical_mm(1.f)) / full).position;
        const auto top = points[apex].position;
        const float turn = dot(unit(top - before), unit(after - top));
        if (turn < .91f && peak > .57f * full && top.z - points.back().position.z > .052f * r)
            plume.taper_from = std::max(.26f, (peak - .32f * r) / full);
    }
    return plume;
}

// Render policy only. The raw measured cuts and the descending-apex policy
// above also feed card witnesses; neither should inherit strand styling.
struct PlumeTail {
    float taper_from{1.f}, terminal_width{}, stagger{};
    unsigned locks{};
    float end{1.f};
};

PlumeTail plume_tail(const Lane &lane, const PlumeEnvelope &plume, float full, float mm, float r) {
    if (full <= 0.f || plume.widest <= 0.f)
        return {};
    // prepare_lane samples uniform arclength. Inspect the shoulder just
    // before the last cut: open ends can have a missing (zero-width) cut.
    const auto n = lane.points.size() - 1;
    const auto &shoulder = plume.stations[9 * n / 10];
    const float relative = (shoulder.right - shoulder.left) / plume.widest;
    const float blunt = smooth((relative - .20f) / .55f);
    const auto top = std::max_element(lane.points.begin(), lane.points.end(),
        [](const auto &p, const auto &q) { return p.position.z < q.position.z; });
    const float tip_z = lane.points.back().position.z;
    const bool rising = top->position.z - tip_z < .045f * full || tip_z > lane.points[4 * n / 5].position.z;
    const bool hooked = plume.taper_from < 1.f;
    const float apex = float(top - lane.points.begin()) / float(n);
    // A compact late arch has one terminal lock. Share its release station
    // before fitting, rather than cutting each fiber at a different apex.
    if (apex > .57f && full < 1.67f * r && top->position.z - tip_z > .052f * r)
        return {apex - .22f, .10f, 2.f * mm / full, 1, std::min(1.f, apex + 12.f * mm / full)};
    if (!rising && !hooked && blunt < .5f)
        return {};
    const float run = std::clamp(1.35f * plume.widest / full, .20f, .39f);
    const float from = hooked ? plume.taper_from : 1.f - run;
    const float width = hooked ? .28f : std::lerp(.76f, .32f, blunt);
    const float stagger = std::min({.62f * (1.f - from), 18.f * mm / full, std::lerp(.11f, .23f, blunt)});
    return {from, width, stagger, unsigned(std::clamp(std::round(plume.widest / (4.f * mm)), 3.f, 8.f))};
}


bool visible_rim(const SourceAnalysis &a, Vec3f point) {
    const auto relative = point - a.cranial.head_center;
    const auto r = a.cranial.skull_radius;
    if (!aperture_zone(a, point) || relative.x < .18f * r || std::abs(relative.y) > .59f * r)
        return true;
    const auto mm = a.frame.canonical_mm(1);
    const auto tolerance = 1.85f * mm + .017f * r;
    const auto front = ray_cast(a.mesh, a.exterior_bvh, point + Vec3f{.42f * r, 0, 0}, {-1, 0, 0},
                                .42f * r + tolerance);
    return front && front->normal.x >= .05f && std::abs(front->position.x - point.x) <= tolerance;
}

// Midpoints protect the aperture even if both controls lie on different
// valid rims. There is no forward span unless hair supports its interior.
} // namespace

bool geodesic_detail::supported_chord(const SourceAnalysis &a, const PathSample &l, const PathSample &r, float embedded) {
    const auto mid = mix(l.position, r.position, .5f);
    if (!visible_rim(a, mid))
        return false;
    if (!aperture_zone(a, mid)) {
        const auto mm = a.frame.canonical_mm(1.f);
        const auto component = r.support.face >= 0 ? a.faces[r.support.face].component : invalid_id;
        return source_span_supported(a, l.position, r.position, 3.2f * mm + embedded, component);
    }
    if (l.support.face < 0 || r.support.face < 0 || crosses_cavity(a, l.position, r.position))
        return false;
    const auto &src = a.faces[r.support.face];
    const auto n = unit(l.outward + r.outward);
    const auto tolerance = a.frame.canonical_mm(1.1) + embedded;
    const SurfaceFilter filter{n, .28f, src.component};
    if (!nearest_exterior(a, mid, tolerance, filter))
        return false;
    // A diagonal chord in a V-notch can have a close rim laterally while
    // showing fabric across the opening along the frontal viewing ray.
    const auto h = a.cranial.head_center;
    const float radius = a.cranial.skull_radius;
    if (mid.x > h.x + .36f * radius && std::abs(mid.y - h.y) < .64f * radius) {
        auto front = ray_cast(a.mesh, a.exterior_bvh, mid + Vec3f{.36f * radius, 0, 0}, {-1, 0, 0},
                              .36f * radius + tolerance);
        if (!front || std::abs(front->position.x - mid.x) > tolerance + .013f * radius)
            return false;
    }
    return true;
}

namespace {

Lane prepare_lane(const SourceAnalysis &a, std::span<const PathSample> raw, FeatureId feature,
                  ComponentId component, bool posterior, const SolveOptions &o) {
    Lane lane{feature, component, {}, {}, -1, posterior};
    if (raw.size() < 2)
        return lane;
    Arc arc(raw);
    const auto n = std::max(o.points_per_curve, std::min(100u, 1u + static_cast<unsigned>(
        std::ceil(arc.s.back() / (.053f * a.cranial.skull_radius)))));
    const float mm = a.frame.canonical_mm(1);
    lane.points.resize(n);
    lane.depth.resize(n);
    for (std::uint32_t j = 0; j < n; ++j)
        lane.points[j] = arc.at(raw, float(j) / float(n - 1));
    const auto stride = std::min(4u, n - 1);
    for (std::uint32_t j = 0;;) {
        const auto &p = lane.points[j];
        const auto hit = ray_cast(a.mesh, a.exterior_bvh, p.position - p.outward * (.13f * mm),
                                  p.outward * -1, mm * 15, p.support.face);
        const auto slab = hit ? (dot(hit->normal, p.outward) < -.10f ? hit->distance * .62f : mm * .9f)
                              : mm * 2.9f;
        lane.depth[j] = std::clamp(slab, .20f * mm, 4.5f * mm);
        if (j == n - 1)
            break;
        j = std::min(j + stride, n - 1);
    }
    for (std::uint32_t j = 0; j < n - 1; j += stride) {
        const auto end = std::min(j + stride, n - 1);
        for (auto k = j + 1; k < end; ++k)
            lane.depth[k] = std::lerp(lane.depth[j], lane.depth[end], float(k - j) / float(end - j));
    }
    return lane;
}

// The undercoat follows the actual rear wall. Keep its silhouette open where
// the scan has a split or no wall, particularly between ponytails.
std::vector<Lane> posterior_columns(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o) {
    std::vector<Lane> out;
    if (a.cavity.posterior_curtain.size() < 2)
        return out;
    const auto h = a.cranial.head_center;
    const float r = a.cranial.skull_radius;
    const float back = a.exterior_bvh.nodes.front().bounds.min.x - .05f * r;
    for (int i = -68; i <= 68; ++i) {
        const float y = h.y + .84f * r * float(i) / 68.f;
        std::vector<PathSample> run;
        auto finish = [&] {
            if (run.size() >= 4) {
                const auto face = run[run.size() / 2].support.face;
                auto lane = prepare_lane(a, run, f.feature_by_face[face], a.faces[face].component, true, o);
                if (!lane.points.empty())
                    out.push_back(std::move(lane));
            }
            run.clear();
        };
        const auto &slices = a.cavity.posterior_curtain;
        for (auto it = slices.rbegin(); it != slices.rend(); ++it) {
            if (y < it->y_min || y > it->y_max || (!run.empty() && run.back().position.z - it->z > .11f * r))
                finish();
            if (y < it->y_min || y > it->y_max)
                continue;
            const auto outside = ray_cast(a.mesh, a.exterior_bvh, {back, y, it->z}, {1, 0, 0}, h.x - back - .055f * r);
            auto hit = ray_cast(a.mesh, a.exterior_bvh, {h.x - .14f * r, y, it->z}, {-1, 0, 0}, 2.6f * r);
            if (!hit || (std::abs(y - h.y) < .50f * r && outside && outside->normal.x < -.43f &&
                a.faces[outside->ref.face].component == a.faces[hit->ref.face].component &&
                hit->position.x - outside->position.x < .47f * r &&
                (run.empty() || !crosses_cavity(a, run.back().position, outside->position))))
                hit = outside;
            if (!hit || hit->position.x > h.x - .055f * r || f.feature_by_face[hit->ref.face] < 0 ||
                (!run.empty() && (length(hit->position - run.back().position) > .20f * r ||
                 a.faces[hit->ref.face].component != a.faces[run.back().support.face].component))) {
                finish();
                continue;
            }
            run.push_back({hit->position, hit->normal, hit->ref});
        }
        finish();
    }
    return out;
}

// Center-out columns miss rear lobes separated by a center part or a gap.
// A supported rear lane also supplies a continuous undercoat route there.
void fill_posterior_lobes(const SourceAnalysis &a, const FlowAndFeatures &f, const SolveOptions &o,
                          const std::vector<Lane> &exterior, std::vector<Lane> &undercoat) {
    constexpr std::size_t target = 112;
    if (undercoat.size() >= target)
        return;
    const float r = a.cranial.skull_radius;
    const float inverse = 1.f / (.10f * r);
    const auto h = a.cranial.head_center;
    std::unordered_set<Cell, CellHash> covered;
    const auto cell = [&](const Lane &lane) { return cell_at(lane.points[lane.points.size() / 2].position, inverse); };
    for (const auto &lane : undercoat)
        covered.emplace(cell(lane));
    for (const auto &lane : exterior) {
        if (lane.points.empty())
            continue;
        const auto type = kind(f, lane.feature);
        if (accent(type))
            continue;
        std::size_t begin = 0, best = 0, count = 0;
        for (std::size_t j = 0; j < lane.points.size(); ++j) {
            const auto &p = lane.points[j];
            const auto rel = p.position - h;
            const bool rear = rel.x < -.12f * r && std::abs(rel.y) < 1.22f * r &&
                              p.position.z > a.cavity.z_min - .15f * r && p.position.z < a.cavity.z_max;
            if (!rear || p.support.face < 0) {
                begin = j + 1;
                continue;
            }
            if (j - begin + 1 > count) {
                best = begin;
                count = j - begin + 1;
            }
        }
        if (count < 4)
            continue;
        const auto span = std::span(lane.points).subspan(best, count);
        if (length(span.back().position - span.front().position) < .13f * r ||
            covered.contains(cell_at(span[count / 2].position, inverse)))
            continue;
        auto fill = prepare_lane(a, span, lane.feature, lane.component, true, o);
        if (fill.points.empty())
            continue;
        covered.emplace(cell(fill));
        undercoat.push_back(std::move(fill));
        if (undercoat.size() >= target)
            break;
    }
}

float lock_score(const Lane &a, const Lane &b, float reach) {
    if (a.component != b.component || a.posterior != b.posterior)
        return INFINITY;
    float worst = 0;
    for (float u : {.04f, .24f, .52f, .78f, .96f}) {
        const auto station = [u](const Lane &lane) {
            return std::min(lane.points.size() - 2, std::size_t(u * float(lane.points.size() - 1)));
        };
        const auto i = station(a), j = station(b);
        const auto &pa = a.points[i];
        const auto &pb = b.points[j];
        const auto ta = unit(a.points[i + 1].position - pa.position);
        const auto tb = unit(b.points[j + 1].position - pb.position);
        if (dot(ta, tb) < .70f || dot(pa.outward, pb.outward) < .55f)
            return INFINITY;
        worst = std::max(worst, length(pa.position - pb.position));
        if (worst > reach)
            return INFINITY;
    }
    return worst;
}

} // namespace

bool geodesic_detail::cavity_clear(const SourceAnalysis &a, Vec3f from, Vec3f to) {
    if (crosses_cavity(a, from, to) || open_barrier_crossed(a, from, to))
        return false;
    // An open scan has no reliable global inside/outside test. At the mouth
    // and cheeks demand local inward support, even in gaps in the lining BVH.
    const float mm = a.frame.canonical_mm(1), r = a.cranial.skull_radius;
    const auto hc = a.cranial.head_center;
    for (float t : {.25f, .5f, .75f}) {
        const auto p = mix(from, to, t);
        if (!aperture_zone(a, p))
            continue;
        if (!visible_rim(a, p))
            return false;
        if (p.z > hc.z + .22f * r)
            continue;
        if (near_scalp(a.scalp, p, 6.5f * mm))
            continue;
        const auto h = nearest_exterior(a, p, 16.f * mm, {});
        if (h && dot(p - h->position, h->normal) <= .55f * mm && !crosses_cavity(a, p, h->position))
            continue;
        const auto wall = ray_cast(a.mesh, a.exterior_bvh, p, {1, 0, 0}, .36f * r);
        if (wall && wall->normal.x >= .12f && !crosses_cavity(a, p, wall->position))
            continue;
        if (std::abs(p.y - hc.y) > .26f * r) {
            const Vec3f lat{0.f, p.y >= hc.y ? 1.f : -1.f, 0.f};
            const auto side_wall = ray_cast(a.mesh, a.exterior_bvh, p, lat, .28f * r);
            if (side_wall && dot(side_wall->normal, lat) >= .18f && !crosses_cavity(a, p, side_wall->position))
                continue;
        }
        return false;
    }
    return true;
}

namespace {

bool inside_segment(const SourceAnalysis &a, Vec3f from, Vec3f to) {
    const auto d = to - from;
    const auto len = length(d);
    const auto eps = a.frame.canonical_mm(.08f);
    return cavity_clear(a, from, to) && (len <= 2 * eps ||
           !ray_cast(a.mesh, a.exterior_bvh, from + d * (eps / len), d * (1 / len), len - 2 * eps));
}

} // namespace

Vec3f geodesic_detail::inset_core(const SourceAnalysis &a, const PathSample &p) {
    const float mm = a.frame.canonical_mm(1), r = a.cranial.skull_radius;
    const auto n = p.outward;
    const auto opposite = ray_cast(a.mesh, a.exterior_bvh, p.position - n * (.10f * mm),
                                   n * -1.f, .42f * r, p.support.face);
    float depth = .85f * mm;
    if (opposite)
        depth = dot(opposite->normal, n) < -.25f ? .39f * (opposite->distance + .1f * mm)
                                                 : std::min(depth, .30f * opposite->distance);
    if (aperture_zone(a, p.position))
        depth = std::min(depth, 2.2f * mm);
    depth = std::clamp(depth, .09f * mm, .105f * r);
    auto core = p.position - n * depth;
    if (crosses_cavity(a, p.position, core))
        core = p.position - n * (.09f * mm);
    return core;
}

float geodesic_detail::turn_cos(Vec3f a, Vec3f b, Vec3f c) {
    return dot(unit(b - a), unit(c - b));
}

namespace {

bool fair_core(const SourceAnalysis &a, std::vector<Vec3f> &path, std::size_t start_j = 1) {
    bool modified = false;
    const auto mm = a.frame.canonical_mm(1);
    const std::size_t j_min = std::max<std::size_t>(1, start_j);
    for (std::size_t j = j_min; j + 1 < path.size();) {
        const auto l = path[j - 1], p = path[j], r = path[j + 1];
        if (turn_cos(l, p, r) >= .25f) {
            ++j;
            continue;
        }
        // A dual-graph walk is a staircase. Remove a dogleg when its chord
        // stays inside the measured shell, including around short backtracks.
        const float turn = turn_cos(l, p, r);
        const bool local_backtrack = turn < -.72f &&
            std::min(length(p - l), length(r - p)) < 4 * mm && cavity_clear(a, l, r);
        if (length(r - l) > .12f * mm && (inside_segment(a, l, r) || local_backtrack)) {
            path.erase(path.begin() + j);
            modified = true;
            j = std::max(j_min, j - 1);
            continue;
        }
        auto left = mix(l, p, .57f), right = mix(r, p, .57f);
        // Cut the corner within that local corridor, retaining its end stations.
        if (length(left - right) > .12f * mm && inside_segment(a, left, right) &&
            inside_segment(a, l, left) && inside_segment(a, right, r)) {
            const auto center = mix(mix(left, right, .5f), p, .28f);
            if (inside_segment(a, left, center) && inside_segment(a, center, right) &&
                turn_cos(left, center, right) > turn_cos(l, p, r)) {
                path[j] = left;
                path.insert(path.begin() + j + 1, {center, right});
                modified = true;
                j += 3;
                continue;
            }
        }
        ++j;
    }
    // Bevel the remaining dual-graph hairpin doglegs in the measured corridor.
    for (int pass = 0; pass < 3; ++pass) {
        for (std::size_t j = j_min; j + 1 < path.size();) {
            const auto l = path[j - 1], p = path[j], r = path[j + 1];
            const float turn = turn_cos(l, p, r);
            if (turn >= -.88f) {
                ++j;
                continue;
            }
            if (length(r - l) > .10f * mm &&
                std::min(length(p - l), length(r - p)) < 8.f * mm && cavity_clear(a, l, r)) {
                path.erase(path.begin() + j);
                modified = true;
                j = std::max(j_min, j - 1);
                continue;
            }
            const auto left = mix(l, p, .55f), right = mix(r, p, .55f);
            const auto center = mix(mix(left, right, .5f), p, .20f);
            if (length(left - l) > .05f * mm && length(center - left) > .05f * mm &&
                length(right - center) > .05f * mm && length(r - right) > .05f * mm &&
                cavity_clear(a, l, left) && cavity_clear(a, left, center) &&
                cavity_clear(a, center, right) && cavity_clear(a, right, r) &&
                turn_cos(left, center, right) > turn) {
                path[j] = left;
                path.insert(path.begin() + j + 1, {center, right});
                modified = true;
                j += 3;
                continue;
            }
            ++j;
        }
    }
    return modified;
}

// Route around a peeled fold when all direct chords hit it. Use a bounded
// cross-section of the local lock and require a measured inward support
// at the bypass, so it cannot become a chord bridging two remote locks.
} // namespace

std::optional<Vec3f> geodesic_detail::core_bypass(const SourceAnalysis &a, Vec3f from, Vec3f to, Vec3f normal) {
    const float mm = a.frame.canonical_mm(1), r = a.cranial.skull_radius;
    const auto delta = to - from;
    const auto dir = unit(delta);
    if (length(delta) > .20f * r)
        return {};
    auto u = unit(cross(dir, normal));
    if (length(u) < .1f)
        u = unit(cross(dir, std::abs(dir.z) < .8f ? Vec3f{0,0,1} : Vec3f{1,0,0}));
    const auto v = cross(dir, u);
    const auto center = mix(from, to, .5f);
    for (float radius : {1.1f * mm, 2.4f * mm, 4.2f * mm, 7.f * mm, .12f * r}) {
        for (int k = 0; k < 12; ++k) {
            const float angle = k * .52359878f;
            const auto probe = center + (u * std::cos(angle) + v * std::sin(angle)) * radius;
            const auto hit = nearest_exterior(a, probe, std::max(3.f * mm, .10f * r), {});
            if (!hit || dot(probe - hit->position, hit->normal) > .15f * mm ||
                solid_gap(a, probe) < -.08f * r)
                continue;
            if (cavity_clear(a, from, probe) && cavity_clear(a, probe, to))
                return probe;
        }
    }
    return {};
}


std::optional<ScalpPin> geodesic_detail::local_scalp_pin(const SourceAnalysis &a, const PathSample &front, Vec3f inset) {
    const float r = a.cranial.skull_radius;
    const auto pin = a.scalp.is_explicit
        ? region_pin(a, front.position, authored_roof_reach * r, front.outward)
        : pin_to_scalp(a.scalp, front.position, 1.1801f * r);
    if (!pin)
        return {};
    const auto root = scalp_pin_position(a.scalp, *pin);
    const auto delta = front.position - root;
    const auto distance = length(delta);
    // The buried stem can run through overlapping hair sheets. Its chord
    // still has to leave the scalp on the outside and clear the cavity wall.
    if (distance <= 1.18f * r && dot(delta, scalp_normal(a, *pin)) >= .14f * distance &&
        cavity_clear(a, root, inset) && scalp_approach_supported(a, root, front.position))
        return pin;
    auto entry = front;
    entry.position = inset;
    return a.scalp.is_explicit && authored_root_entry_supported(a, *pin, entry) ? pin : std::nullopt;
}

ScalpRoute geodesic_detail::scalp_route(const SourceAnalysis &a, const GeodesicField &g, PathSample front, bool stem,
                       bool shallow, bool allow_raised_entry) {
    const float r = a.cranial.skull_radius, mm = a.frame.canonical_mm(1);
    auto face = front.support.face;
    if (!active(a, face))
        return {};
    auto route_point = [&](const PathSample &p) {
        return shallow ? p.position - p.outward * (.12f * mm) : inset_core(a, p);
    };
    const auto inset = route_point(front);
    const auto stem_landing = [&](const ScalpPin &pin, PathSample entry, Vec3f inset_position) {
        if (!stem || length(scalp_pin_position(a.scalp, pin) - entry.position) <
            (allow_raised_entry && !a.scalp.is_explicit ? .38f : .19f) * r)
            return true;
        entry.position = inset_position;
        return a.scalp.is_explicit && authored_root_entry_supported(a, pin, entry);
    };
    if (const auto pin = local_scalp_pin(a, front, inset); pin && stem_landing(*pin, front, inset))
        return {*pin, {scalp_pin_position(a.scalp, *pin), inset}, front.support};
    // A raised lock's side-wall normal need not match the scalp normal.
    // Retry the measured stem seat with the same corridor used by stem detection.
    if (stem && allow_raised_entry && a.scalp.is_explicit) {
        if (const auto pin = region_pin(a, front.position, authored_roof_reach * r);
            pin && authored_root_entry_supported(a, *pin, front))
            return {*pin, {scalp_pin_position(a.scalp, *pin), inset}, front.support};
    }
    std::vector<Vec3f> core{inset};
    auto shell_entry = front.support;
    std::optional<ScalpPin> local_landing;
    bool bridged_lining = false;
    auto previous = front.position;
    bool connected = g.upstream[face] >= 0;
    // Keep the face chain through real hinges and measured ties. Cursor samples
    // are independent of triangle density. Insert a nearer station at a crease
    // where a coarse chord would leave the shell.
    if (connected) {
        std::vector<PathSample> section{front};
        // A coarse centerline chord can clip a deeply folded cavity wall.
        // Subdivide along the original face chain before trying a shallower
        // route along the same sheet. Never jump across the peeled lining.
        auto append = [&](auto &&self, std::size_t left, std::size_t right) -> bool {
            const auto &from = section[left];
            const auto &to = section[right];
            const auto end = route_point(to);
            auto add = [&](Vec3f p, SurfaceRef ref) {
                if (length(p - core.back()) > .12f * mm) {
                    core.push_back(p);
                    shell_entry = ref;
                }
            };
            auto supported = [&](Vec3f p, Vec3f q) {
                return scalp_approach_supported(a, p, q);
            };
            if (supported(core.back(), end)) {
                add(end, to.support);
                return true;
            }
            if (right - left > 1) {
                const auto middle = left + (right - left) / 2;
                return self(self, left, middle) && self(self, middle, right);
            }
            auto shallow_from = from.position - from.outward * (.13f * mm);
            auto shallow_to = to.position - to.outward * (.13f * mm);
            const bool shallow_start = supported(core.back(), shallow_from);
            if (shallow_start && supported(shallow_from, shallow_to)) {
                add(shallow_from, from.support);
                add(shallow_to, to.support);
                return true;
            }
            const auto &tri = a.mesh.triangles[from.support.face];
            for (int k = 0; k < 3; ++k) {
                const auto edge = a.topology.twin[3 * std::size_t(from.support.face) + k];
                if (edge < 0 || edge / 3 != to.support.face)
                    continue;
                const auto hinge = mix(a.mesh.vertices[tri[(k + 1) % 3]], a.mesh.vertices[tri[(k + 2) % 3]], .5f);
                const auto q = hinge - unit(from.outward + to.outward) * (.13f * mm);
                if (shallow_start && supported(shallow_from, q) && supported(q, shallow_to)) {
                    add(shallow_from, from.support);
                    add(q, from.support);
                    add(shallow_to, to.support);
                    return true;
                }
            }
            for (const auto &target : {end, shallow_to}) {
                const auto bypass = core_bypass(a, core.back(), target, from.outward);
                if (bypass && supported(core.back(), *bypass) && supported(*bypass, target)) {
                    add(*bypass, from.support);
                    add(target, to.support);
                    return true;
                }
            }
            return false;
        };
        while (g.upstream[face] != face) {
            face = g.upstream[face];
            const auto p = sample(a, {face, center_bary});
            section.push_back(p);
            const bool terminal = g.upstream[face] == face;
            if (terminal || length(p.position - previous) >= (shallow ? .031f : .065f) * r) {
                const auto x = route_point(p);
                if (!inside_segment(a, core.back(), x) && section.size() > 2) {
                    const auto near = route_point(section[section.size() - 2]);
                    if (length(near - core.back()) > .18f * mm && scalp_approach_supported(a, core.back(), near) &&
                        scalp_approach_supported(a, near, x)) {
                        core.push_back(near);
                        shell_entry = section[section.size() - 2].support;
                        if (length(x - near) > .12f * mm) {
                            core.push_back(x);
                            shell_entry = p.support;
                        }
                    } else if (!append(append, 0, section.size() - 1)) {
                        break;
                    }
                } else if (!append(append, 0, section.size() - 1)) {
                    break;
                }
                local_landing = local_scalp_pin(a, p, core.back());
                if (local_landing && stem_landing(*local_landing, p, core.back())) {
                    if (a.scalp.is_explicit && !scalp_approach_supported(a, scalp_pin_position(a.scalp, *local_landing), core.back())) {
                        auto entry = p;
                        entry.position = core.back();
                        bridged_lining = authored_root_entry_supported(a, *local_landing, entry);
                    }
                    break;
                }
                local_landing.reset();
                section.assign(1, p);
                previous = p.position;
            }
        }
    }
    if (stem && !local_landing)
        return {};
    const float fallback_reach = a.scalp.is_explicit ? authored_roof_reach * r : (connected ? .42f : .36f) * r;
    auto pin = local_landing ? local_landing : region_pin(a, core.back(), fallback_reach);
    if (!pin)
        return {};
    auto root = scalp_pin_position(a.scalp, *pin);
    const float max_fallback_gap = a.scalp.is_explicit ? authored_roof_reach * r : (connected ? .58f : .48f) * r;
    // Disconnected P2 hair strips/waves may sit up to 0.48*r outside the scalp cap.
    if (!local_landing && length(root - core.back()) > max_fallback_gap)
        return {};
    if (!bridged_lining && a.scalp.is_explicit && !scalp_approach_supported(a, root, core.back())) {
        auto terminal_entry = sample(a, {face, center_bary});
        terminal_entry.position = core.back();
        bridged_lining = authored_root_entry_supported(a, *pin, terminal_entry);
    }
    if (bridged_lining) {
        // The terminal sample is the only exception. Keep the measured rail
        // assembled above, including its strict checks between shell stations.
        core.push_back(root);
        std::reverse(core.begin(), core.end());
        return {*pin, std::move(core), shell_entry};
    }
    if (!scalp_approach_supported(a, root, core.back())) {
        if (stem)
            return {};
        bool bridged = false;
        if (const auto wp = core_bypass(a, root, core.back(), front.outward);
            wp && scalp_approach_supported(a, root, *wp) && scalp_approach_supported(a, *wp, core.back())) {
            if (length(*wp - core.back()) > .18f * mm)
                core.push_back(*wp);
            bridged = true;
        }
        if (!bridged) {
            const float sy = std::copysign(1.f, core.back().y - a.cranial.head_center.y);
            for (Vec3f lift : {Vec3f{0, 0, .18f * r}, Vec3f{-.10f * r, 0, .24f * r},
                               Vec3f{-.14f * r, .16f * r * sy, .16f * r}, Vec3f{0, .20f * r * sy, .14f * r}}) {
                const auto alt_pin = region_pin(a, core.back() + lift, .30f * r, {}, &*pin);
                if (!alt_pin)
                    continue;
                const auto alt_root = scalp_pin_position(a.scalp, *alt_pin);
                if (length(alt_root - core.back()) > .68f * r)
                    continue;
                if (scalp_approach_supported(a, alt_root, core.back())) {
                    pin = alt_pin;
                    root = alt_root;
                    bridged = true;
                    break;
                }
                const auto mid_arch = mix(alt_root, core.back(), .5f) + lift * .45f;
                if (scalp_approach_supported(a, alt_root, mid_arch) && scalp_approach_supported(a, mid_arch, core.back())) {
                    pin = alt_pin;
                    root = alt_root;
                    if (length(mid_arch - core.back()) > .18f * mm)
                        core.push_back(mid_arch);
                    bridged = true;
                    break;
                }
            }
        }
        if (!bridged)
            return {};
    }
    while (!core.empty() && length(core.back() - root) <= .18f * mm)
        core.pop_back();
    core.push_back(root);
    std::reverse(core.begin(), core.end());

    // Limit the shortcut to a short slab around the measured route, even when
    // a long segment in the air could miss every triangle of an open scan.
    std::vector<Vec3f> reduced{root};
    for (std::size_t i = 0; i + 1 < core.size();) {
        auto next = i + 1;
        for (std::size_t j = i + 2; j < core.size() && j <= i + 4; ++j) {
            if (length(core[j] - core[i]) > .19f * r || !inside_segment(a, core[i], core[j]) ||
                !scalp_approach_supported(a, core[i], core[j], false))
                break;
            next = j;
        }
        reduced.push_back(core[next]);
        i = next;
    }
    // Round corners in the channel. Interior checks keep a shortcut from
    // rounding out through the bend of a coil or the outside of a plait.
    for (int pass = 0; pass < 2; ++pass) {
        for (std::size_t j = 1; j + 1 < reduced.size(); ++j) {
            const auto p = reduced[j];
            const auto q = mix(p, mix(reduced[j - 1], reduced[j + 1], .5f), .45f);
            if (length(q - p) < .045f * r && inside_segment(a, reduced[j - 1], q) &&
                inside_segment(a, q, reduced[j + 1]) && scalp_approach_supported(a, reduced[j - 1], q, false) &&
                scalp_approach_supported(a, q, reduced[j + 1], false))
                reduced[j] = q;
        }
    }
    auto faired = reduced;
    const bool faired_changed = fair_core(a, faired);
    auto supported = [&](const std::vector<Vec3f> &path) {
        for (std::size_t j = 1; j < path.size(); ++j)
            if (!scalp_approach_supported(a, path[j - 1], path[j]))
                return false;
        return true;
    };
    if (faired_changed && !supported(faired)) {
        if (!supported(reduced))
            return {};
        return {*pin, std::move(reduced), shell_entry};
    }
    if (!faired_changed && !supported(reduced))
        return {};
    return {*pin, std::move(faired), shell_entry};
}

void geodesic_detail::ScalpRouteTreeCache::build(const SourceAnalysis &a, const GeodesicField &g,
                                                 const SolveOptions &o,
                                                 std::span<const std::pair<FaceId, std::uint8_t>> requests) {
    const std::size_t n_faces = g.upstream.size();
    if (n_faces == 0 || requests.empty())
        return;
    const float r = a.cranial.skull_radius;
    const float mm = a.frame.canonical_mm(1);

    std::vector<FaceId> per_mode[4];
    for (const auto &[f, mb] : requests) {
        if (f >= 0 && std::size_t(f) < n_faces && active(a, f))
            per_mode[mb & 3u].push_back(f);
    }

    for (unsigned mode = 0; mode < 4u; ++mode) {
        auto &req = per_mode[mode];
        if (req.empty())
            continue;
        std::sort(req.begin(), req.end());
        req.erase(std::unique(req.begin(), req.end()), req.end());

        const bool stem = (mode & 2u) != 0u;
        const bool shallow = (mode & 1u) != 0u;
        const float step_dist = (shallow ? .031f : .065f) * r;
        auto route_point = [&](const PathSample &p) {
            return shallow ? p.position - p.outward * (.12f * mm) : inset_core(a, p);
        };
        auto stem_landing = [&](const ScalpPin &pin, PathSample entry, Vec3f inset_position) {
            if (!stem || length(scalp_pin_position(a.scalp, pin) - entry.position) < .19f * r)
                return true;
            entry.position = inset_position;
            return a.scalp.is_explicit && authored_root_entry_supported(a, pin, entry);
        };

        auto &table = modes_[mode];
        table.computed.assign(n_faces, 0u);
        table.routes.resize(n_faces);

        std::vector<FaceId> next_st(n_faces, -1);
        std::vector<FaceId> closure;
        closure.reserve(req.size() * 2);
        std::vector<std::uint8_t> in_closure(n_faces, 0u);

        for (FaceId f0 : req) {
            FaceId cur = f0;
            while (cur >= 0 && std::size_t(cur) < n_faces && active(a, cur) && !in_closure[cur]) {
                in_closure[cur] = 1u;
                closure.push_back(cur);
                if (g.upstream[cur] < 0 || g.upstream[cur] == cur) {
                    next_st[cur] = cur;
                    break;
                }
                const Vec3f prev_pos = sample(a, {cur, center_bary}).position;
                FaceId walk = cur;
                while (g.upstream[walk] != walk) {
                    const FaceId nxt = g.upstream[walk];
                    if (nxt < 0 || nxt == walk)
                        break;
                    walk = nxt;
                    if (g.upstream[walk] == walk || length(sample(a, {walk, center_bary}).position - prev_pos) >= step_dist)
                        break;
                }
                next_st[cur] = walk;
                cur = walk;
            }
        }

        // Compute deterministic topological level for each face in the station tree.
        std::vector<int> level(n_faces, -1);
        int max_level = 0;
        std::vector<FaceId> chain;
        for (FaceId f : closure) {
            if (level[f] >= 0)
                continue;
            chain.clear();
            FaceId cur = f;
            while (cur >= 0 && level[cur] < 0) {
                level[cur] = -2; // visiting
                chain.push_back(cur);
                const FaceId nxt = next_st[cur];
                if (nxt < 0 || nxt == cur || level[nxt] == -2)
                    break;
                cur = nxt;
            }
            int base_lv = 0;
            if (!chain.empty()) {
                const FaceId tail_nxt = next_st[chain.back()];
                if (tail_nxt >= 0 && tail_nxt != chain.back() && level[tail_nxt] >= 0)
                    base_lv = level[tail_nxt] + 1;
            }
            for (std::size_t k = chain.size(); k-- > 0;) {
                level[chain[k]] = base_lv;
                max_level = std::max(max_level, base_lv);
                ++base_lv;
            }
        }

        // Map each closure face to compact index 0..M-1 for lightweight per-face step storage.
        const std::size_t M = closure.size();
        std::vector<int> face_to_slot(n_faces, -1);
        for (std::size_t idx = 0; idx < M; ++idx)
            face_to_slot[closure[idx]] = static_cast<int>(idx);

        struct FaceStep {
            std::uint8_t kind{}; // 0 = step, 1 = landed, 2 = terminal, 3 = full_fallback
            bool step_ok{};
            bool bridged_lining{};
            ScalpPin pin{};
            SurfaceRef entry{};
            Vec3f inset0{};
            std::vector<Vec3f> pts;
        };
        std::vector<FaceStep> steps(M);

        // Parallel Phase A: independent local_scalp_pin + 1-station append for every closure face.
        parallel_ranges(M, o.thread_count, 32, [&](std::size_t first, std::size_t last) {
            std::vector<PathSample> section;
            for (std::size_t idx = first; idx < last; ++idx) {
                const FaceId f = closure[idx];
                auto &st = steps[idx];
                const auto p0 = sample(a, {f, center_bary});
                st.inset0 = route_point(p0);
                st.entry = p0.support;
                if (const auto lp = local_scalp_pin(a, p0, st.inset0); lp && stem_landing(*lp, p0, st.inset0)) {
                    st.kind = 1u;
                    st.pin = *lp;
                    if (a.scalp.is_explicit && !scalp_approach_supported(a, scalp_pin_position(a.scalp, *lp), st.inset0)) {
                        auto entry = p0;
                        entry.position = st.inset0;
                        st.bridged_lining = authored_root_entry_supported(a, *lp, entry);
                    }
                    continue;
                }
                const FaceId par = next_st[f];
                if (par < 0 || par == f) {
                    st.kind = 2u;
                    continue;
                }
                section.clear();
                section.push_back(p0);
                FaceId walk = f;
                while (walk != par && g.upstream[walk] >= 0 && g.upstream[walk] != walk) {
                    walk = g.upstream[walk];
                    section.push_back(sample(a, {walk, center_bary}));
                }
                std::vector<Vec3f> core{st.inset0};
                SurfaceRef shell_entry = p0.support;
                auto append_fn = [&](auto &&self, std::size_t left, std::size_t right) -> bool {
                    const auto &from = section[left];
                    const auto &to = section[right];
                    const auto end = route_point(to);
                    auto add = [&](Vec3f pt, SurfaceRef ref) {
                        if (length(pt - core.back()) > .12f * mm) {
                            core.push_back(pt);
                            shell_entry = ref;
                        }
                    };
                    auto sup = [&](Vec3f p, Vec3f q) { return scalp_approach_supported(a, p, q); };
                    if (sup(core.back(), end)) {
                        add(end, to.support);
                        return true;
                    }
                    if (right - left > 1) {
                        const auto mid = left + (right - left) / 2;
                        return self(self, left, mid) && self(self, mid, right);
                    }
                    const auto shallow_from = from.position - from.outward * (.13f * mm);
                    const auto shallow_to = to.position - to.outward * (.13f * mm);
                    const bool shallow_start = sup(core.back(), shallow_from);
                    if (shallow_start && sup(shallow_from, shallow_to)) {
                        add(shallow_from, from.support);
                        add(shallow_to, to.support);
                        return true;
                    }
                    const auto &tri = a.mesh.triangles[from.support.face];
                    for (int k = 0; k < 3; ++k) {
                        const auto edge = a.topology.twin[3 * std::size_t(from.support.face) + k];
                        if (edge < 0 || edge / 3 != to.support.face)
                            continue;
                        const auto hinge = mix(a.mesh.vertices[tri[(k + 1) % 3]], a.mesh.vertices[tri[(k + 2) % 3]], .5f);
                        const auto q = hinge - unit(from.outward + to.outward) * (.13f * mm);
                        if (shallow_start && sup(shallow_from, q) && sup(q, shallow_to)) {
                            add(shallow_from, from.support);
                            add(q, from.support);
                            add(shallow_to, to.support);
                            return true;
                        }
                    }
                    for (const auto &target : {end, shallow_to}) {
                        const auto bypass = core_bypass(a, core.back(), target, from.outward);
                        if (bypass && sup(core.back(), *bypass) && sup(*bypass, target)) {
                            add(*bypass, from.support);
                            add(target, to.support);
                            return true;
                        }
                    }
                    return false;
                };
                const auto &p_par = section.back();
                const auto x = route_point(p_par);
                bool ok = true;
                if (!inside_segment(a, core.back(), x) && section.size() > 2) {
                    const auto near = route_point(section[section.size() - 2]);
                    if (length(near - core.back()) > .18f * mm && scalp_approach_supported(a, core.back(), near) &&
                        scalp_approach_supported(a, near, x)) {
                        core.push_back(near);
                        shell_entry = section[section.size() - 2].support;
                        if (length(x - near) > .12f * mm) {
                            core.push_back(x);
                            shell_entry = p_par.support;
                        }
                    } else if (!append_fn(append_fn, 0, section.size() - 1)) {
                        ok = false;
                    }
                } else if (!append_fn(append_fn, 0, section.size() - 1)) {
                    ok = false;
                }
                st.step_ok = ok;
                st.entry = shell_entry;
                if (ok && length(core.back() - x) > .12f * mm && !scalp_approach_supported(a, core.back(), x))
                    st.kind = 3u;
                st.pts = std::move(core);
            }
        });

        // Bucket closure slots by level (0..max_level).
        std::vector<std::vector<std::size_t>> levels(static_cast<std::size_t>(max_level) + 1);
        for (std::size_t idx = 0; idx < M; ++idx)
            levels[static_cast<std::size_t>(level[closure[idx]])].push_back(idx);

        // Assemble exact raw_core along the tree (zero cumulative over-smoothing),
        // then run reduced + 2 rounding passes + fair_core ONCE per unique requested face in parallel!
        std::vector<std::uint8_t> bridged_flag(M, 0u);
        std::vector<std::uint8_t> raw_ready(M, 0u);
        std::vector<ScalpRoute> raw_routes(M); // core in [root -> ... -> inset0] order

        auto assemble_raw = [&](std::size_t idx) {
            const FaceId f = closure[idx];
            const auto &st = steps[idx];
            if (st.kind == 1u) {
                bridged_flag[idx] = st.bridged_lining ? 1u : 0u;
                raw_routes[idx] = {st.pin, {scalp_pin_position(a.scalp, st.pin), st.inset0}, st.entry};
                raw_ready[idx] = 1u;
                return;
            }
            if (st.kind == 3u || st.kind == 2u || !st.step_ok) {
                // Terminal, disconnected, or broke on first step: exact scalp_route (already faired).
                table.routes[f] = scalp_route(a, g, sample(a, {f, center_bary}), stem, shallow, false);
                table.computed[f] = 1u;
                raw_routes[idx] = table.routes[f];
                bridged_flag[idx] = 1u; // already finalized, do not re-smooth
                raw_ready[idx] = 1u;
                return;
            }
            const FaceId par = next_st[f];
            const int par_slot = face_to_slot[par];
            if (par_slot < 0 || !raw_ready[par_slot] || raw_routes[par_slot].core.empty()) {
                raw_routes[idx] = {};
                raw_ready[idx] = 1u;
                return;
            }
            const auto &pr = raw_routes[par_slot];
            std::vector<Vec3f> core = pr.core;
            for (std::size_t k = st.pts.size(); k-- > 0;) {
                const Vec3f pt = st.pts[k];
                if (length(pt - core.back()) > .12f * mm)
                    core.push_back(pt);
            }
            bridged_flag[idx] = bridged_flag[par_slot];
            raw_routes[idx] = {pr.pin, std::move(core), pr.shell_entry};
            raw_ready[idx] = 1u;
        };

        // Raw chain assembly only appends points and needs no BVH queries.
        for (const auto &lv : levels) {
            for (std::size_t slot : lv)
                assemble_raw(slot);
        }

        // Now finalize ONLY the unique requested faces in parallel (100% exact single-pass fairing!).
        parallel_ranges(req.size(), o.thread_count, 16, [&](std::size_t first, std::size_t last) {
            for (std::size_t ri = first; ri < last; ++ri) {
                const FaceId f = req[ri];
                if (table.computed[f])
                    continue;
                table.computed[f] = 1u;
                const int slot = face_to_slot[f];
                if (slot < 0 || raw_routes[slot].core.empty()) {
                    table.routes[f] = {};
                    continue;
                }
                const auto &rr = raw_routes[slot];
                if (bridged_flag[slot] || rr.core.size() <= 2) {
                    table.routes[f] = rr;
                    continue;
                }
                const auto &core = rr.core;
                std::vector<Vec3f> reduced{core.front()};
                for (std::size_t i = 0; i + 1 < core.size();) {
                    auto next = i + 1;
                    for (std::size_t j = i + 2; j < core.size() && j <= i + 4; ++j) {
                        if (length(core[j] - core[i]) > .19f * r || !inside_segment(a, core[i], core[j]) ||
                            !scalp_approach_supported(a, core[i], core[j], false))
                            break;
                        next = j;
                    }
                    reduced.push_back(core[next]);
                    i = next;
                }
                for (int pass = 0; pass < 2; ++pass) {
                    for (std::size_t j = 1; j + 1 < reduced.size(); ++j) {
                        const auto p = reduced[j];
                        const auto q = mix(p, mix(reduced[j - 1], reduced[j + 1], .5f), .45f);
                        if (length(q - p) < .045f * r && inside_segment(a, reduced[j - 1], q) &&
                            inside_segment(a, q, reduced[j + 1]) && scalp_approach_supported(a, reduced[j - 1], q, false) &&
                            scalp_approach_supported(a, q, reduced[j + 1], false))
                            reduced[j] = q;
                    }
                }
                auto faired = reduced;
                const bool changed = fair_core(a, faired);
                auto supported = [&](const std::vector<Vec3f> &path) {
                    for (std::size_t j = 1; j < path.size(); ++j)
                        if (!scalp_approach_supported(a, path[j - 1], path[j]))
                            return false;
                    return true;
                };
                if (changed && !supported(faired)) {
                    if (!supported(reduced)) {
                        table.routes[f] = {};
                        continue;
                    }
                    table.routes[f] = {rr.pin, std::move(reduced), rr.shell_entry};
                    continue;
                }
                if (!changed && !supported(reduced)) {
                    table.routes[f] = {};
                    continue;
                }
                table.routes[f] = {rr.pin, std::move(faired), rr.shell_entry};
            }
        });
    }
}

ScalpRoute geodesic_detail::ScalpRouteTreeCache::query(const SourceAnalysis &a, const GeodesicField &g,
                                                       PathSample front, bool stem, bool shallow) const {
    const float r = a.cranial.skull_radius, mm = a.frame.canonical_mm(1);
    const FaceId f = front.support.face;
    if (!active(a, f))
        return {};
    const auto inset = shallow ? front.position - front.outward * (.12f * mm) : inset_core(a, front);
    auto stem_landing = [&](const ScalpPin &pin, PathSample entry, Vec3f inset_position) {
        if (!stem || length(scalp_pin_position(a.scalp, pin) - entry.position) < .19f * r)
            return true;
        entry.position = inset_position;
        return a.scalp.is_explicit && authored_root_entry_supported(a, pin, entry);
    };
    if (const auto lp = local_scalp_pin(a, front, inset); lp && stem_landing(*lp, front, inset))
        return {*lp, {scalp_pin_position(a.scalp, *lp), inset}, front.support};

    const unsigned mode = (stem ? 2u : 0u) | (shallow ? 1u : 0u);
    const auto &table = modes_[mode];
    if (std::size_t(f) >= table.computed.size() || !table.computed[f])
        return scalp_route(a, g, front, stem, shallow, false);
    const auto &base = table.routes[f];
    if (base.core.empty())
        return {};
    auto out = base;
    if (length(inset - out.core.back()) > .12f * mm) {
        if (out.core.size() >= 2 && length(inset - out.core[out.core.size() - 2]) <= .19f * r &&
            inside_segment(a, out.core[out.core.size() - 2], inset) &&
            scalp_approach_supported(a, out.core[out.core.size() - 2], inset, false)) {
            out.core.back() = inset;
        } else if (scalp_approach_supported(a, out.core.back(), inset)) {
            out.core.push_back(inset);
        } else {
            return scalp_route(a, g, front, stem, shallow, false);
        }
    }
    return out;
}


Vec3f geodesic_detail::scalp_normal(const SourceAnalysis &a, ScalpPin pin) {
    const auto t = a.scalp.mesh.triangles[pin.triangle];
    const auto &n = a.scalp.vertex_normals;
    return unit(n[t[0]] * pin.barycentric.x + n[t[1]] * pin.barycentric.y + n[t[2]] * pin.barycentric.z);
}

Vec3f geodesic_detail::scalp_flow(const SourceAnalysis &a, Vec3f p, Vec3f n) {
    const auto &part = a.parting;
    Vec3f direction;
    if (part.mode == MTG_PART_WHORL) {
        const Vec3f radial{p.x - part.whorl_center.x, p.y - part.whorl_center.y, 0.f};
        direction = radial + cross(Vec3f{0.f, 0.f, 1.f}, radial) * .24f;
    } else {
        const float side = std::copysign(1.f, part.distance(p));
        direction = {-.23f - side * part.slope, side, 0.f};
    }
    return unit(direction - n * dot(direction, n));
}

// Repair the span in place by adding projected stations. This avoids moving
// a whole bank of lateral/weave points to the nearest sheet of a spiral.
bool geodesic_detail::append_surface(const SourceAnalysis &a, const DraftPoint &left, const DraftPoint &right,
                    unsigned remaining, std::vector<DraftPoint> &out) {
    if (length(right.sample.position - left.sample.position) < 1e-8f)
        return true;
    const float mm = a.frame.canonical_mm(1);
    if (supported_chord(a, left.sample, right.sample, .35f * mm)) {
        out.push_back(right);
        return true;
    }
    if (!remaining || right.sample.support.face < 0)
        return false;
    auto mid = blend(left.sample, right.sample, .5f);
    const SurfaceFilter filter{mid.outward, .45f, a.faces[right.sample.support.face].component};
    auto projection = nearest_exterior(a, mid.position, 5 * mm, filter);
    if (!projection)
        return false;
    mid = {projection->position, projection->normal, projection->ref};
    DraftPoint p{mid, std::lerp(left.radius, right.radius, .5f),
                 std::lerp(left.volume_depth, right.volume_depth, .5f)};
    if (length(p.sample.position - left.sample.position) < .06f * mm ||
        length(p.sample.position - right.sample.position) < .06f * mm)
        return false;
    return append_surface(a, left, p, remaining - 1, out) && append_surface(a, p, right, remaining - 1, out);
}


namespace {
// An interface holds a station on a second rail. Continuations overlap the
// first rail tangentially; the distance from crown must advance at both ends.
// Arc length is evaluated after merging, so the visible end of a rail is never
// a consequence of a fixed integration distance or a UV/curvature cut.
struct RailJoin {
    std::size_t rail{};
    std::size_t station{};
    float score{INFINITY};
};

float rail_progress(const SourceAnalysis &a, const GeodesicField &g, const PathSample &p) {
    const auto q = p.position - a.cranial.head_center;
    const auto r = a.cranial.skull_radius;
    const float axial = std::max(0.f, .60f * r - q.z);
    if (p.support.face < 0 || !std::isfinite(g.distance[p.support.face]))
        return axial;
    return g.distance[p.support.face];
}

Vec3f rail_direction(const Lane &rail, std::size_t i) {
    const auto first = i > 1 ? i - 2 : 0;
    const auto last = std::min(i + 2, rail.points.size() - 1);
    return unit(rail.points[last].position - rail.points[first].position);
}

void extend_rails(const SourceAnalysis &a, const FlowAndFeatures &f, const GeodesicField &g,
                  const SolveOptions &o, std::vector<Lane> &lanes) {
    struct Station { std::uint32_t lane, point; };
    using Bank = std::vector<Station>;
    const auto r = a.cranial.skull_radius;
    const auto mm = a.frame.canonical_mm(1);
    const float reach = .155f * r;
    const float inverse = 1.f / reach;
    std::unordered_map<Cell, Bank, CellHash> cells;
    std::vector<std::array<float, 2>> extent(lanes.size());
    for (std::size_t i = 0; i < lanes.size(); ++i) {
        auto &l = lanes[i];
        if (l.points.empty() || l.raised_region >= 0 || f.relief_lobe(l.component) ||
            pulled_sheet(a, f, l.feature, l.points[l.points.size() / 2].position))
            continue; // Attachment distance on the cap runs opposite to the gather.
        auto front = rail_progress(a, g, l.points.front());
        auto back = rail_progress(a, g, l.points.back());
        if (front - back > .28f * r &&
            allows_ascending_tip(a, f, l.feature, l.points[l.points.size() / 2].position) &&
            kind(f, l.feature) != FeatureKind::ahoge) {
            std::reverse(l.points.begin(), l.points.end());
            std::reverse(l.depth.begin(), l.depth.end());
            std::swap(front, back);
        }
        extent[i] = {front, back};
        for (std::size_t j = 0; j < l.points.size(); j += 3)
            cells[cell_at(l.points[j].position, inverse)].push_back({std::uint32_t(i), std::uint32_t(j)});
    }
    std::vector<std::array<RailJoin, 2>> joins(lanes.size());
    parallel_ranges(lanes.size(), o.thread_count, 16, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto &rail = lanes[i];
            if (rail.points.empty() || rail.raised_region >= 0 || f.relief_lobe(rail.component) ||
                pulled_sheet(a, f, rail.feature, rail.points[rail.points.size() / 2].position))
                continue;
            const auto lkind = kind(f, rail.feature);
            for (int side = 0; side < 2; ++side) {
                if (side && (lkind == FeatureKind::bang || lkind == FeatureKind::ahoge ||
                             lkind == FeatureKind::cheek_petal))
                    continue; // These features have a measured, open rim.
                const auto end = side ? rail.points.size() - 1 : 0;
                const auto &p = rail.points[end];
                const auto direction = rail_direction(rail, end) * (side ? 1.f : -1.f);
                const auto query = cell_at(p.position, inverse);
                auto &best = joins[i][side];
                for (int z = -1; z <= 1; ++z)
                    for (int y = -1; y <= 1; ++y)
                        for (int x = -1; x <= 1; ++x) {
                            auto it = std::as_const(cells).find({query.x + x, query.y + y, query.z + z});
                            if (it == cells.end())
                                continue;
                            for (const auto &[index, j] : it->second) {
                                if (i == index)
                                    continue;
                                const auto &other = lanes[index];
                                const auto okind = kind(f, other.feature);
                                if (rail.component != other.component || rail.posterior != other.posterior ||
                                    (side && okind != lkind && accent(okind)))
                                    continue;
                                const auto new_arc = (extent[index][side] - extent[i][side]) * (side ? 1.f : -1.f);
                                if (new_arc < .11f * r || (side && j + 3 >= other.points.size()) || (!side && j < 3))
                                    continue;
                                const auto &q = other.points[j];
                                const auto delta = q.position - p.position;
                                const float distance = length(delta);
                                if (distance > (side ? std::min(reach, 5.f * mm) : reach) || distance < .09f * mm ||
                                    dot(delta, direction) < -.21f * distance ||
                                    dot(p.outward, q.outward) < .30f)
                                    continue;
                                const auto advance = (rail_progress(a, g, q) - extent[i][side]) * (side ? 1.f : -1.f);
                                // Two turns of a hook can overlap in height. Continue only
                                // from the corresponding intrinsic station on the lock.
                                if (advance < -.075f * r || advance > std::max(.10f * r, 2.1f * distance))
                                    continue;
                                const auto outgoing = rail_direction(other, j) * (side ? 1.f : -1.f);
                                const float flow = dot(direction, outgoing);
                                const float forward = side ? .62f : .08f;
                                if (flow < (side ? .87f : .62f) || dot(outgoing, delta) < forward * distance ||
                                    dot(delta, direction) < forward * distance)
                                    continue;
                                const bool discontinuity = p.support.face < 0 || q.support.face < 0 ||
                                    a.faces[p.support.face].component != a.faces[q.support.face].component;
                                const float score = distance / r + .17f * (1 - flow) +
                                    (discontinuity ? .045f : 0.f) - .095f * std::min(1.4f, new_arc / r);
                                if (score >= best.score)
                                    continue;
                                if (!supported_chord(a, p, q, mm) ||
                                    (!inside_segment(a, inset_core(a, p), inset_core(a, q)) &&
                                     (distance > .052f * r || crosses_cavity(a, p.position, q.position))))
                                    continue;
                                best = {index, j, score};
                            }
                        }
            }
        }
    });
    std::vector<Lane> whole(lanes.size());
    const auto limits = exterior_lane_limits(a);
    const auto &shell = a.exterior_bvh.nodes.front().bounds;
    // Reserve the root approach before attaching remote fragments. A chain
    // that already spans the coat can still be rooted in its own lock.
    const float rail_budget = std::min(1.46f * (shell.max.z - shell.min.z), 1160.f * mm);
    parallel_ranges(lanes.size(), o.thread_count, 16, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            if (lanes[i].points.empty())
                continue;
            std::vector<PathSample> before, after;
            const auto &own_path = lanes[i].points;
            float used = 0.f;
            for (std::size_t j = 1; j < own_path.size(); ++j)
                used += length(own_path[j].position - own_path[j-1].position);
            for (int side = 0; side < 2; ++side) {
                auto &out = side ? after : before;
                auto row = i;
                auto progress = extent[i][side];
                for (int hop = 0; hop < (side ? 1 : 8); ++hop) {
                    const auto link = joins[row][side];
                    if (!std::isfinite(link.score) || link.rail == i)
                        break;
                    const auto &p = lanes[link.rail].points;
                    const auto sign = side ? 1.f : -1.f;
                    const auto end = side ? p.size() : 0;
                    const auto n = side ? end - link.station : link.station + 1;
                    auto furthest = sign * progress;
                    const auto &current = lanes[row].points;
                    auto previous = side ? current.back().position : current.front().position;
                    float addition = 0.f;
                    bool repeated = false;
                    for (std::size_t j = 0; j < n; ++j) {
                        const auto k = side ? link.station + j : link.station - j;
                        addition += length(p[k].position - previous);
                        previous = p[k].position;
                        if (used + addition > rail_budget) {
                            repeated = true;
                            break;
                        }
                        const auto station = sign * rail_progress(a, g, p[k]);
                        if (station + .25f * r < furthest) {
                            repeated = true;
                            break;
                        }
                        furthest = std::max(furthest, station);
                    }
                    if (repeated)
                        break;
                    used += addition;
                    progress = sign * furthest;
                    if (side)
                        out.insert(out.end(), p.begin() + link.station, p.end());
                    else
                        out.insert(out.end(), p.rbegin() + (p.size() - 1 - link.station), p.rend());
                    row = link.rail;
                }
            }
            if (before.empty() && after.empty())
                continue;
            const auto &own = lanes[i];
            std::vector<PathSample> path;
            path.reserve(before.size() + own.points.size() + after.size());
            path.insert(path.end(), before.rbegin(), before.rend());
            path.insert(path.end(), own.points.begin(), own.points.end());
            path.insert(path.end(), after.begin(), after.end());
            // Fair short junctions before uniform sampling. Restrict the edit to
            // the local shell, especially at the inside of a ringlet.
            auto original = path;
            for (std::size_t j = 1; j + 1 < path.size(); ++j) {
                const auto &p = original[j];
                const auto q = mix(original[j - 1].position, original[j + 1].position, .5f);
                const auto edited = mix(p.position, q, .32f);
                if (length(edited - p.position) > 1.1f * mm)
                    continue;
                if (supported_chord(a, original[j - 1], {edited, p.outward, p.support}, mm) &&
                    supported_chord(a, {edited, p.outward, p.support}, original[j + 1], mm))
                    path[j].position = edited;
            }
            if (!allows_ascending_tip(a, f, own.feature, own.points[own.points.size() / 2].position)) {
                const auto range = exterior_lane_range(limits, std::span<const PathSample>(path));
                path.resize(range.first + range.count);
                path.erase(path.begin(), path.begin() + range.first);
                if (range.reverse)
                    std::reverse(path.begin(), path.end());
            }
            orient_hanging_rail(a, f, own.feature, path);
            whole[i] = prepare_lane(a, path, own.feature, own.component, own.posterior, o);
        }
    });
    for (std::size_t i = 0; i < lanes.size(); ++i)
        if (!whole[i].points.empty())
            lanes[i] = std::move(whole[i]);
}
} // namespace

#if defined(MTG_BUILD_CARDS_V2)
void extend_card_flow_potential(StructuralAnalysis &analysis) {
    const auto &source = analysis.source;
    auto &field = analysis.field;
    // The attachment forest includes supported transitions past the flow
    // segmentation cuts. Extend the scalar orientation to those faces.
    std::vector<FaceId> prefix;
    for (FaceId face = 0; face < FaceId(field.distance.size()); ++face) {
        if (std::isfinite(field.distance[face]) || field.upstream[face] < 0)
            continue;
        auto cursor = face;
        prefix.clear();
        while (!std::isfinite(field.distance[cursor]) && field.upstream[cursor] >= 0 &&
               field.upstream[cursor] != cursor) {
            prefix.push_back(cursor);
            cursor = field.upstream[cursor];
        }
        if (!std::isfinite(field.distance[cursor]))
            continue;
        auto center = position(source, {cursor, center_bary});
        for (auto i = prefix.rbegin(); i != prefix.rend(); ++i) {
            const auto next = *i;
            const auto point = position(source, {next, center_bary});
            field.distance[next] = field.distance[cursor] + length(point - center);
            cursor = next;
            center = point;
        }
    }
}

std::vector<Vec3f> card_directed_field(const StructuralAnalysis &analysis, const SolveOptions &options) {
    auto field = directed_field(analysis.source, analysis.flow, analysis.field, options);
    const auto &source = analysis.source;
    const auto &braids = analysis.flow.braids;
    std::vector<Vec3f> braid_axis(braids.sections.size());
    for (const auto &link : braids.links) {
        if (link.kind == BraidSectionLinkKind::counter_winding_pair)
            continue;
        const auto along = unit(braids.sections[link.to].center - braids.sections[link.from].center);
        braid_axis[link.to] = braid_axis[link.to] + along;
        braid_axis[link.from] = braid_axis[link.from] + along;
    }
    for (std::size_t i = 0; i < field.size(); ++i) {
        const auto refined = analysis.flow.flow[i].tangent_axis;
        if (dot(refined, field[i]) > .5f)
            field[i] = unit(mix(field[i], refined, .65f));
        const auto upstream = analysis.field.upstream[i];
        if (upstream < 0 || upstream == FaceId(i) || analysis.flow.feature_by_face[i] < 0)
            continue;
        const auto point = position(source, {FaceId(i), center_bary});
        const auto prior = position(source, {upstream, center_bary});
        const auto guide = unit(tangent(point - prior, source.faces[i].normal));
        const auto height = point.z - source.cranial.head_center.z;
        if (height < -.38f * source.cranial.skull_radius && std::abs(dot(guide, field[i])) > .55f &&
            length(point - prior) < .12f * source.cranial.skull_radius && dot(guide, field[i]) < 0.f)
            field[i] = field[i] * -1.f;
        const auto band = braids.section_by_face.empty() ? invalid_id : braids.section_by_face[i];
        if (band >= 0) {
            const auto axial = tangent(unit(braid_axis[band]), source.faces[i].normal);
            if (length(axial) > .48f) {
                const auto direction = unit(axial);
                const auto oriented = dot(direction, field[i]) < 0.f ? field[i] * -1.f : field[i];
                field[i] = unit(mix(oriented, direction, .59f));
            }
        }
    }
    return field;
}

bool route_card_rail(const StructuralAnalysis &analysis, CardFlowRail &rail) {
    if (rail.lane.points.size() < 2 || rail.lane.feature < 0 ||
        std::size_t(rail.lane.feature) >= analysis.flow.features.size())
        return false;
    if (rail.route.core.empty())
        rail.route = scalp_route(analysis.source, analysis.field, rail.lane.points.front(), false, true, false);
    rail.frames = stream_sections(rail.lane);
    return !rail.route.core.empty() && rail.route.shell_entry.face >= 0 &&
           rail.frames.size() == rail.lane.points.size();
}

static std::optional<CardFlowRail> trace_card_flow_impl(const StructuralAnalysis &analysis, std::span<const Vec3f> field,
    SurfaceRef seed, bool origin, std::span<const FaceId> raised_faces, const SculptedCardTip *sculpted) {
    const auto &a = analysis.source;
    const auto &f = analysis.flow;
    const auto &g = analysis.field;
    if (seed.face < 0 || f.feature_by_face[seed.face] < 0 || !std::isfinite(g.distance[seed.face]) ||
        length(field[seed.face]) < .5f)
        return {};
    const float radius = a.cranial.skull_radius;
    const auto type = kind(f, f.feature_by_face[seed.face]);
    const auto origin_relative = position(a, seed) - a.cranial.head_center;
    const bool axial = !f.has_updo_bun && type != FeatureKind::ahoge && type != FeatureKind::drill &&
                       origin_relative.z > -.45f * radius;
    const bool at_origin = origin && (!a.parting.split() ||
        std::abs(a.parting.distance(position(a, seed))) < a.frame.canonical_mm(.7f));
    const auto back = at_origin ? std::vector{sample(a, seed)} : trace_arm(a, f, g, field, seed, -1, 12.f * radius, axial, true);
    const auto ahead = sculpted ? std::vector{sample(a, sculpted->apex)} :
        trace_arm(a, f, g, field, seed, 1, 12.f * radius, axial, true);
    CardFlowRail result;
    auto &points = result.lane.points;
    points.reserve(back.size() + ahead.size() - 1);
    points.insert(points.end(), back.rbegin(), back.rend());
    points.insert(points.end(), ahead.begin() + 1, ahead.end());
    if (sculpted) {
        const auto &apex = ahead.front();
        points.pop_back(); // The integration began infinitesimally inside the incident face.
        const float step = a.frame.canonical_mm(.85f);
        while (points.size() > 1 && length(points.back().position - apex.position) < step)
            points.pop_back();
        if (points.empty() || dot(unit(apex.position - points.back().position), sculpted->direction) < -.12f)
            return {};
        points.push_back(apex);
    }
    if (points.size() < 5)
        return {};

    const auto root = points.front();
    const auto tip = points.back();
    const auto root_distance = g.distance[root.support.face];
    const auto tip_distance = g.distance[tip.support.face];
    const auto region = raised_region(a, f, seed.face);
    result.stem = type == FeatureKind::ahoge || region >= 0;
    const float extent = Arc(points).s.back();
    if (extent < (sculpted && sculpted->braid_lobe ? .065f : result.stem ? .13f : .24f) * radius ||
        (!sculpted && !result.stem && tip_distance < root_distance + .10f * radius && origin_relative.z > -.6f * radius))
        return {};
    // Reject crown dead ends and return strokes. An elevated stem is measured
    // as a separate feature and is allowed to terminate above the crown.
    const auto end = tip.position - a.cranial.head_center;
    if (!result.stem && end.z > .58f * radius && std::hypot(end.x, end.y) < 1.04f * radius &&
        g.distance[tip.support.face] < .65f * radius)
        return {};
    result.route = scalp_route(a, g, root, result.stem, true, region >= 0);
    if (result.route.core.empty())
        return {};
    result.lane.feature = f.feature_by_face[seed.face];
    const auto &braid_sections = f.braids.section_by_face;
    if (!braid_sections.empty() && std::ranges::any_of(points, [&](const auto &p) {
            return braid_sections[p.support.face] >= 0 && kind(f, f.feature_by_face[p.support.face]) == FeatureKind::braid_lobe;
        })) {
        const auto it = std::ranges::find_if(points, [&](const auto &p) {
            return kind(f, f.feature_by_face[p.support.face]) == FeatureKind::braid_lobe;
        });
        result.lane.feature = f.feature_by_face[it->support.face];
    }
    result.lane.component = a.faces[seed.face].component;
    result.lane.raised_region = region;
    // Preserve measured hinge samples and the exact endpoints while bounding the rig size.
    if (points.size() > 64) {
        std::vector<PathSample> stations;
        stations.reserve(64);
        for (std::size_t i = 0; i < 64; ++i)
            stations.push_back(points[i * (points.size() - 1) / 63]);
        points = std::move(stations);
    }
    result.frames = stream_sections(result.lane);
    // Lay the blades in the measured tangent plane. Parallel transport alone
    // accumulates roll around a curl and can turn a wide card edge-on.
    for (std::size_t i = 0; i < result.frames.size(); ++i) {
        auto &section = result.frames[i];
        const auto t = section.frame.tangent;
        auto outward = points[i].outward * 2.f;
        if (i > 0)
            outward = outward + points[i - 1].outward;
        if (i + 1 < points.size())
            outward = outward + points[i + 1].outward;
        const auto normal = unit(tangent(outward, t));
        if (length(normal) > .5f)
            section.frame = {normal, unit(cross(t, normal)), t};
    }
    if (!raised_faces.empty())
        result.cuts = measure_plume(a, g, result.lane, result.frames, raised_faces, true).measured;
    return result;
}

std::optional<CardFlowRail> trace_card_flow(const StructuralAnalysis &analysis, std::span<const Vec3f> field,
    SurfaceRef seed, bool origin, std::span<const FaceId> raised_faces) {
    return trace_card_flow_impl(analysis, field, seed, origin, raised_faces, nullptr);
}

std::optional<CardFlowRail> trace_sculpted_card_tip(const StructuralAnalysis &analysis, std::span<const Vec3f> field,
    const SculptedCardTip &tip, std::span<const FaceId> raised_faces) {
    auto seed = tip.apex;
    seed.barycentric = mix(seed.barycentric, center_bary, .015f);
    return trace_card_flow_impl(analysis, field, seed, false, raised_faces, &tip);
}
#endif

StructuralLockSet build_structural_locks(const StructuralAnalysis &analysis, const SolveOptions &o,
                                         std::uint32_t lock_limit, bool retain_measured_cuts) {
    const auto &[a, f, g, traces] = analysis;
    StructuralLockSet locks;
    auto &lanes = locks.lanes;
    lanes.resize(traces.paths.size());
    parallel_ranges(lanes.size(), o.thread_count, 20, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto &route = traces.paths[i];
            auto raw = std::span(traces.samples).subspan(route.samples.first, route.samples.count);
            lanes[i] = prepare_lane(a, raw, route.feature, route.component, false, o);
            lanes[i].raised_region = route.raised_region;
        }
    });
    auto undercoat = posterior_columns(a, f, o);
    fill_posterior_lobes(a, f, o, lanes, undercoat);
    lanes.insert(lanes.end(), std::make_move_iterator(undercoat.begin()), std::make_move_iterator(undercoat.end()));
    extend_rails(a, f, g, o, lanes);
    auto &scalp_routes = locks.scalp_routes;
    auto &stem_lanes = locks.stem_lanes;
    scalp_routes.resize(lanes.size());
    stem_lanes.resize(lanes.size());
    parallel_ranges(lanes.size(), o.thread_count, 16, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto &lane = lanes[i];
            if (lane.points.empty())
                continue;
            stem_lanes[i] = lane.raised_region >= 0 || kind(f, lane.feature) == FeatureKind::ahoge ||
                (!f.relief_lobe(lane.component) && std::any_of(lane.points.begin(), lane.points.end(),
                    [&](const PathSample &q) { return lifted_crown(a, q.position); }));
            auto &route = scalp_routes[i];
            const bool raised_entry = lane.raised_region >= 0;
            route = scalp_route(a, g, lane.points.front(), stem_lanes[i], false, raised_entry);
            if (route.core.empty())
                route = scalp_route(a, g, lane.points.front(), stem_lanes[i], true, raised_entry);
        }
    });
    const auto join_reach = .26f * a.cranial.skull_radius;
    const auto join_inverse = 1.f / join_reach;
    std::unordered_multimap<Cell, std::size_t, CellHash> rooted;
    for (std::size_t i = 0; i < lanes.size(); ++i)
        if (!scalp_routes[i].core.empty())
            rooted.emplace(cell_at(lanes[i].points.front().position, join_inverse), i);
    parallel_ranges(lanes.size(), o.thread_count, 24, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            const auto &lane = lanes[i];
            auto &route = scalp_routes[i];
            if (lane.points.empty() || !route.core.empty() || stem_lanes[i])
                continue;
            const auto &front = lane.points.front();
            const auto here = inset_core(a, front);
            const auto cell = cell_at(front.position, join_inverse);
            float best = join_reach;
            std::size_t donor = lanes.size();
            for (int z = -1; z <= 1; ++z)
                for (int y = -1; y <= 1; ++y)
                    for (int x = -1; x <= 1; ++x) {
                        const auto [begin, end] = std::as_const(rooted).equal_range({cell.x + x, cell.y + y, cell.z + z});
                        for (auto it = begin; it != end; ++it) {
                            const auto k = it->second;
                            const auto &other = lanes[k];
                            if (other.raised_region >= 0 || lane.component != other.component ||
                                dot(front.outward, other.points.front().outward) < .50f ||
                                dot(unit(lane.points[1].position - front.position),
                                    unit(other.points[1].position - other.points.front().position)) < .50f)
                                continue;
                            if (aperture_zone(a, mix(front.position, other.points.front().position, .5f)) &&
                                (front.position.y - a.cranial.head_center.y) *
                                        (other.points.front().position.y - a.cranial.head_center.y) < 0.f &&
                                std::abs(front.position.y - other.points.front().position.y) > .14f * a.cranial.skull_radius)
                                continue;
                            const auto there = scalp_routes[k].core.back();
                            const float distance = length(here - there);
                            const bool ok_seg = inside_segment(a, there, here) ||
                                (distance <= a.frame.canonical_mm(14) && scalp_approach_supported(a, there, here));
                            if (std::pair{distance, k} < std::pair{best, donor} && ok_seg) {
                                donor = k;
                                best = distance;
                            }
                        }
                    }
            if (donor < lanes.size()) {
                route = scalp_routes[donor];
                if (best > a.frame.canonical_mm(.12f))
                    route.core.push_back(here);
                fair_core(a, route.core);
            }
        }
    });
    auto &representative = locks.representative;
    auto &eligible = locks.eligible;
    std::unordered_multimap<Cell, StructuralLockId, CellHash> nearby;
    const float reach = std::min(a.frame.canonical_mm(8), .115f * a.cranial.skull_radius);
    const float inverse = 1.f / reach;
    for (std::size_t i = 0; i < lanes.size(); ++i) {
        auto &lane = lanes[i];
        if (scalp_routes[i].core.empty())
            continue;
        const auto c = cell_at(lane.points[lane.points.size() / 2].position, inverse);
        float best = INFINITY;
        for (int z = -1; z <= 1; ++z)
            for (int y = -1; y <= 1; ++y)
                for (int x = -1; x <= 1; ++x) {
                    auto [it, end] = nearby.equal_range({c.x + x, c.y + y, c.z + z});
                    for (; it != end; ++it) {
                        const auto id = it->second;
                        const auto &other = lanes[representative[id]];
                        if (lane.raised_region != other.raised_region)
                            continue;
                        const auto score = lock_score(lane, other, reach);
                        if (score < best) {
                            best = score;
                            lane.structural_lock_id = id;
                        }
                    }
                }
        if (lane.structural_lock_id < 0) {
            if (representative.size() >= lock_limit)
                continue;
            lane.structural_lock_id = StructuralLockId(representative.size());
            representative.push_back(i);
            nearby.emplace(c, lane.structural_lock_id);
        }
        eligible.push_back(i);
    }
    if (representative.empty())
        throw SolveError(MTG_NO_GROOM, a.scalp.is_explicit ? "Explicit scalp has no supported hair lanes"
                                                            : "No supported lanes on the hair exterior");

    std::vector<std::vector<FaceId>> plume_faces(f.raised_stems.size());
    for (FaceId id = 0; id < FaceId(a.faces.size()); ++id) {
        const auto region = raised_region(a, f, id);
        if (active(a, id) && region >= 0 && std::isfinite(g.distance[id]))
            plume_faces[region].push_back(id);
    }
    locks.sections.resize(lanes.size());
    locks.plumes.resize(lanes.size());
    parallel_ranges(lanes.size(), o.thread_count, 16, [&](auto first, auto last) {
        for (auto i = first; i < last; ++i) {
            locks.sections[i] = stream_sections(lanes[i]);
            const auto region = lanes[i].raised_region;
            if (region >= 0)
                locks.plumes[i] = measure_plume(a, g, lanes[i], locks.sections[i], plume_faces[region], retain_measured_cuts);
        }
    });
    return locks;
}

GroomDraft synthesize_clumps(const StructuralAnalysis &analysis, const SolveOptions &o,
                             StructuralLockSet &locks, MtgSolveStats &stats, CardWitnesses *card_witnesses) {
    const auto &a = analysis.source;
    const auto &f = analysis.flow;
    const auto &lanes = locks.lanes;
    const auto &stem_lanes = locks.stem_lanes;
    const auto &sections = locks.sections;
    const auto &plumes = locks.plumes;
    const auto &representative = locks.representative;
    const auto &eligible = locks.eligible;
    const auto budget = o.render_budget();
    GroomDraft draft;
    // Realistic v2 uses local feature IDs. Cards v1 collects section data
    // without changing ABI 101 plait membership or render-lane sampling.
    const bool groom = !f.retain_braid_graph;
    draft.tracked_plaits = groom && !f.plait_by_face.empty();
    draft.scalp_routes = std::move(locks.scalp_routes);
    draft.guide_curve_count = std::uint32_t(representative.size());
    const auto reserve = std::min(budget / 5u, budget - draft.guide_curve_count);
    // Some area samples do not admit a continuous, supported launch. Keep
    // spare candidates on either side of these cuts, then thin after fitting.
    const auto nominal = budget - reserve;
    const auto render_count = nominal + (a.parting.split() ? nominal * 9u / 10u : nominal / 3u);
    const auto count = std::uint64_t(render_count) + draft.guide_curve_count;
    draft.curves.resize(std::size_t(count));

    if (card_witnesses) {
        card_witnesses->resize(lanes.size());
        parallel_ranges(lanes.size(), o.thread_count, 16, [&](auto first, auto last) {
            for (auto i = first; i < last; ++i) {
                auto &witnesses = (*card_witnesses)[i];
                const auto &stations = plumes[i].stations;
                witnesses.reserve(stations.size());
                for (std::size_t j = 0; j < stations.size(); ++j) {
                    const auto &section = stations[j];
                    const auto middle = section.depth[PlumeSection::slices / 2];
                    witnesses.push_back({lanes[i].points[j], section.axis, section.tangent,
                                         section.left, section.right, middle.y - middle.x, section.depth,
                                         lanes[i].raised_region});
                }
            }
        });
    }
    std::vector<double> cumulative;
    // Cache a depth profile per render lane rather than remeasuring its slab
    // for every variation. Raised sections have measured cross-sections.
    struct DepthProfile { float loft{}; bool reversed{}; PlumeTail tail; FaceId plait{invalid_id}; };
    std::vector<DepthProfile> depth_profiles(lanes.size());
    const float mm = a.frame.canonical_mm(1);
    double total = 0;
    for (auto index : eligible) {
        const auto &lane = lanes[index];
        // Local lanes retain their area allocation even when several share a lock.
        const float full = Arc(lane.points).s.back();
        const float arc = full / a.cranial.skull_radius;
        const auto ltype = kind(f, lane.feature);
        auto &plait = depth_profiles[index].plait;
        if (draft.tracked_plaits && !lane.posterior && !stem_lanes[index] &&
            ltype != FeatureKind::updo_coil && ltype != FeatureKind::bang && ltype != FeatureKind::cheek_petal) {
            // Membership follows the measured rail, not just the original seed.
            const auto &points = lane.points;
            const auto face = points.back().support.face;
            if (face >= 0)
                plait = f.plait_by_face[face];
            if (plait < 0 && ltype == FeatureKind::braid_lobe)
                plait = f.plait_by_face[f.features[lane.feature].representative];
        }
        // Area draws on isolated lobes only cover the exterior fragment. The
        // same fibers also have to carry the length back through the throat.
        float fill = 1.f;
        if (f.relief_lobe(lane.component)) {
            // Short lobe rails cover only one bank; retain a full draw on
            // both walls without weighting one end by distance to the mount.
            fill = 2.f;
        } else if (plait >= 0) {
            const float distance = length(lane.points.back().position - position(a, {plait, center_bary}));
            fill += .70f * smooth(distance / (1.45f * a.cranial.skull_radius));
        }
        const double updo_boost =
            (f.has_updo_bun && (ltype == FeatureKind::sheet || ltype == FeatureKind::posterior)) ? 1.45 : 1.0;
        // An axial rail replaces area draws. Scale short crests by both
        // width and length; long ribbons retain their full allocation.
        const float axial_weight = lane.raised_region >= 0 ?
            25.f * std::clamp(plumes[index].widest / a.frame.canonical_mm(4.f), 1.f, 5.5f) *
            (groom ? std::clamp(.5f * arc, .35f, 1.f) : 1.f) : 1.f;
        total += (lane.posterior ? 3.4 : std::clamp(.80f + .42f * arc, .92f, 1.46f)) * updo_boost * axial_weight * fill;
        cumulative.push_back(total);
        if (!lane.posterior) {
            const auto &stations = plumes[index].stations;
            const auto depth_at = [&](std::size_t i) {
                if (stations.empty())
                    return lane.depth[i];
                const auto bounds = stations[i].depth[PlumeSection::slices / 2];
                return bounds.y - bounds.x;
            };
            const auto n = lane.points.size() - 1;
            std::array depth{depth_at(n / 4), depth_at(n / 2), depth_at(3 * n / 4)};
            std::sort(depth.begin(), depth.end());
            auto &profile = depth_profiles[index];
            profile.loft = smooth(depth[1] * o.volume_loft / (3.5f * mm));
            if (!stations.empty()) {
                // The principal axis has an arbitrary sign. Choose one depth
                // direction for the whole stem to keep its existing sweep.
                float outward = 0.f;
                for (auto i : {n / 4, n / 2, 3 * n / 4})
                    outward += dot(cross(stations[i].tangent, stations[i].axis), lane.points[i].outward);
                profile.reversed = outward < 0.f;
                if (ltype != FeatureKind::braid_lobe && ltype != FeatureKind::updo_coil)
                    profile.tail = plume_tail(lane, plumes[index], full, mm, a.cranial.skull_radius);
            }
        }
    }
    struct CandidatePlacement { std::uint32_t lane; float width_u; };
    std::vector<CandidatePlacement> placements;
    placements.reserve(draft.curves.size());
    std::size_t point_count = 0, allocation = 0;
    for (std::size_t row = 0; row < draft.curves.size(); ++row) {
        const bool guide = row < draft.guide_curve_count;
        const auto k = guide ? row : row - draft.guide_curve_count;
        const double q = (double(k) + .5) / render_count;
        // Rows are stratified in increasing area order. Walk the allocation
        // once and preserve the original row ordinal for every random draw.
        const double area = q * total;
        if (!guide)
            while (cumulative[allocation] < area)
                ++allocation;
        const auto lane_row = guide ? representative[k] : eligible[allocation];
        float width_u = .5f;
        if (!guide && !plumes[lane_row].stations.empty()) {
            const auto from = allocation ? cumulative[allocation - 1] : 0.;
            width_u = std::clamp(float((area - from) / (cumulative[allocation] - from)), 0.f, 1.f);
        }
        placements.push_back({std::uint32_t(lane_row), width_u});
        const auto length = lanes[lane_row].points.size();
        if (point_count + length > INT32_MAX)
            throw SolveError(MTG_LIMIT_EXCEEDED, "Requested groom exceeds Blender's point domain");
        draft.curves[row].points = {std::uint32_t(point_count), std::uint32_t(length)};
        point_count += length;
    }
    draft.points.resize(point_count);
    parallel_ranges(draft.curves.size(), o.thread_count, 48, [&](auto first, auto last) {
        for (auto row = first; row < last; ++row) {
            const bool guide = row < draft.guide_curve_count;
            const auto [lane_row, width_u] = placements[row];
            const auto &lane = lanes[lane_row];
            const auto &plume_envelope = plumes[lane_row];
            const auto &plume = plume_envelope.stations;
            const auto type = kind(f, lane.feature);
            const bool lateral = type == FeatureKind::cheek_petal;
            auto &c = draft.curves[row];
            c.kind = guide ? CurveKind::macro_guide : lane.posterior ? CurveKind::posterior_undercoat
                                  : lateral ? CurveKind::lateral_fill : CurveKind::fiber;
            c.guide_curve_index = c.lock_id = lane.structural_lock_id;
            c.feature = lane.feature;
            c.source_component = lane.component;
            c.foreground_tier = type == FeatureKind::bang ? MTG_TIER_FRINGE : lateral ? MTG_TIER_CHEEK : MTG_TIER_BODY;
            const auto plait = depth_profiles[lane_row].plait;
            if (plait >= 0 || (!draft.tracked_plaits && type == FeatureKind::braid_lobe)) {
                c.braid_bundle = plait >= 0 ? plait : lane.feature;
                c.updo_region = MTG_UPDO_PLAIT;
            } else if (type == FeatureKind::updo_coil) {
                c.updo_region = MTG_UPDO_COIL;
            } else if (f.has_updo_bun && (type == FeatureKind::sheet || type == FeatureKind::posterior)) {
                if (allows_ascending_tip(a, f, lane.feature, lane.points[lane.points.size() / 2].position))
                    c.updo_region = MTG_UPDO_CAP;
            }
            const auto seed = hash32(o.seed ^ std::uint32_t(row));
            auto rand = [&](unsigned j) { return random01(seed + j); };
            const auto depth_profile = depth_profiles[lane_row];
            const float section_depth = rand(11);
            const float plume_depth = depth_profile.reversed ? 1.f - section_depth : section_depth;
            const float roll = !guide && !plume.empty() ? plume_depth : rand(0);
            // Thin measured sections reuse more of their reliable body and
            // canopy. Thick sections can support a distinct inner and outer
            // layer. Guides keep their original mix.
            const float loft = depth_profile.loft;
            const float inner = guide ? .16f : std::lerp(.09f, .19f, loft);
            const float body = guide ? .50f : std::lerp(.56f, .50f, loft);
            const float canopy = guide ? .88f : std::lerp(.96f, .88f, loft);
            c.layer = lane.posterior ? MTG_LAYER_UNDERCOAT : roll < inner ? MTG_LAYER_UNDERCOAT :
                roll < body ? MTG_LAYER_BODY : roll < canopy ? MTG_LAYER_CANOPY : MTG_LAYER_HALO;
            c.density_key = rand(1);
            c.flyaway_key = rand(2);
            const bool halo = !guide && c.layer == MTG_LAYER_HALO;
            c.feather_tip = rand(3) < (halo ? .72f : .22f);
            c.scalp_route = std::uint32_t(lane_row);
            c.stem_routed = stem_lanes[lane_row];
            const bool relief = f.relief_lobe(lane.component);
            if (!plume.empty())
                c.plume_width_axis = plume.front().axis;
            else if (relief) {
                // Carry the actual width direction from the lobe entrance.
                // This selects ribbon tolerances in the spline fit and the
                // transported, component-limited frame for child dispersion.
                const auto &entry = sections[lane_row].front();
                c.plume_width_axis = unit(entry.frame.offset(entry.lateral));
            }
            const float depth = !guide && !plume.empty() ? std::lerp(.25f, .98f, plume_depth) :
                lane.posterior ? .24f : std::min(.98f, .25f + .20f * c.layer + .14f * rand(4));
            const float width = (rand(5) * 2 - 1) * mm * (relief ? .35f : 1.f) *
                                (type == FeatureKind::thin_wisp
                                     ? .41f
                                     : (f.has_updo_bun && (type == FeatureKind::sheet || type == FeatureKind::posterior)
                                            ? 1.42f
                                            : (c.layer >= MTG_LAYER_CANOPY ? 1.92f : 1.43f)));
            const float phase = rand(6) * 6.2831853f;
            const float start = (guide || c.stem_routed) ? 0.f : .077f * rand(7);
            const bool shaped_tip = type == FeatureKind::bang || type == FeatureKind::cheek_petal || accent(type);
            float end = 1.f;
            const auto &tail = depth_profile.tail;
            const bool free_plume = !guide && tail.locks && c.updo_region < 0;
            float tip_width = width_u, tip_depth = section_depth;
            if (free_plume && tail.locks == 1) {
                end = tail.end - tail.stagger * rand(8);
            } else if (free_plume) {
                // Neighboring fibers share a swept sub-lock, not a random
                // per-point displacement. The longest ridge is off center;
                // its flanks and deeper fibers peel away at different lengths.
                const auto lane_seed = hash32(o.seed ^ hash32(lane_row));
                const float ridge = .30f + .40f * random01(lane_seed);
                const auto cell = std::min(unsigned(width_u * tail.locks), tail.locks - 1);
                const auto key = hash32(lane_seed ^ hash32(cell + 1));
                const float center = (float(cell) + .28f + .44f * random01(key)) / tail.locks;
                const float flank = std::abs(width_u - center) * tail.locks;
                const float sweep = std::abs(width_u - ridge) / std::max(ridge, 1.f - ridge);
                const float retreat = .38f * sweep + .26f * random01(key + 1) + .22f * flank +
                    .14f * (1.f - plume_depth) + .14f * rand(8);
                // Leave a sparse set of leading hairs near the measured edge.
                end -= tail.stagger * (rand(10) < .07f ? .08f * rand(12) : std::min(retreat, 1.f));
                tip_width = std::lerp(ridge, std::lerp(width_u, center, .42f), tail.terminal_width);
                tip_depth = std::lerp(section_depth, .25f + .50f * random01(key + 2), .28f);
            } else if (!plume.empty() && !guide) {
                if (rand(10) > .12f)
                    end -= (.028f + .050f * std::abs(2.f * width_u - 1.f)) * rand(8);
            } else if (!guide && !c.stem_routed && rand(10) >= (shaped_tip ? .54f : .22f)) {
                end -= (halo ? .11f : .077f) * rand(8);
            }
            const float thickness = (.84f + .31f * rand(9)) * (halo ? .86f : 1.f) * mm;
            for (std::uint32_t j = 0; j < c.points.count; ++j) {
                const float u = float(j) / float(c.points.count - 1);
                const float v = std::lerp(start, end, u);
                const float s = v * float(lane.points.size() - 1);
                const std::size_t k0 = std::min(std::size_t(s), lane.points.size() - 2);
                const auto t = s - float(k0);
                auto p = blend(lane.points[k0], lane.points[k0 + 1], t);
                if (!guide && !plume.empty()) {
                    // Contract in the transported cut, not in world XY or
                    // about the rail. Re-sample both depth bounds at the new
                    // width; even the last cross-section retains real loft.
                    const float close = free_plume ? smooth((v - tail.taper_from) / (end - tail.taper_from)) : 0.f;
                    const float w = std::lerp(width_u, tip_width, close);
                    const float h = std::lerp(section_depth, tip_depth, close);
                    const auto left = plume[k0].offset(w, h);
                    const auto right = plume[k0 + 1].offset(w, h);
                    // Start inside the cranial attachment, then converge to
                    // the actual cross-section. No reset at the gather exit.
                    const float open = std::lerp(.80f, 1.f, smooth(v / .085f));
                    float taper = 1.f;
                    if (free_plume && tail.locks == 1)
                        taper = std::lerp(1.f, tail.terminal_width, close);
                    else if (!free_plume && plume_envelope.taper_from < 1.f)
                        taper = std::lerp(1.f, .28f, smooth((v - plume_envelope.taper_from) / (1.f - plume_envelope.taper_from)));
                    p.position = p.position + mix(left, right, t) * (open * taper);
                } else if (!guide) {
                    const auto &left = sections[lane_row][k0], &right = sections[lane_row][k0 + 1];
                    const auto tangent = unit(mix(left.frame.tangent, right.frame.tangent, t));
                    const auto normal = transport_section(left.frame.normal, left.frame.tangent, tangent);
                    const StreamFrame frame{normal, unit(cross(tangent, normal)), tangent};
                    const bool aperture = aperture_zone(a, p.position);
                    const float envelope = .25f + .75f * smooth(u / .16f) * (1 - smooth((u - .80f) / .20f));
                    const float slab = std::lerp(lane.depth[k0], lane.depth[k0 + 1], t);
                    const float inset = std::lerp(.92f, .60f, smooth((u - .55f) / .45f));
                    const float layer = available_solid_room(a, p.position, o.head_clearance_mm * mm,
                        (relief ? std::min(slab, 1.5f * mm) : slab) * (1 - depth) * inset * o.volume_loft);
                    const float weave = width * (.88f + .12f * std::sin(phase + 4 * v)) * envelope;
                    const auto lateral = unit(mix(left.lateral, right.lateral, t));
                    const auto inward = unit(mix(left.outward, right.outward, t)) * -1.f;
                    const auto local = lateral * (weave * (aperture ? .46f : 1.f)) +
                                       inward * (aperture ? std::min(layer, mm * .6f) : layer);
                    p.position = p.position + frame.offset(local);
                }
                auto &out = draft.points[c.points.first + j];
                out.sample = p;
                out.volume_depth = depth;
                const float taper = std::pow(std::max(0.f, 1 - u * u), 1.45f);
                const float body_r = std::min(o.root_radius_mm, .43f);
                const float tip_r = std::min(o.tip_radius_mm, body_r);
                out.radius = thickness * std::lerp(tip_r, body_r, taper);
            }
        }
    });
    stats.macro_lock_count = stats.guide_curve_count = draft.guide_curve_count;
    stats.render_curve_count = render_count;
    return draft;
}

namespace {
// Hair Dynamics takes at least one proxy for every lock, so local clump
// exemplars cannot each own a physical lock. Cluster whole trajectories while
// keeping the representative rows for export, editing and guide selection.
void cluster_motion_locks(const SourceAnalysis &a, GroomDraft &draft, unsigned limit) {
    struct Signature {
        std::array<Vec3f, 4> points;
        int tier, region, side;
        float distance_squared(const Signature &other) const {
            float sum = 0.f;
            for (std::size_t j = 0; j < points.size(); ++j) {
                const auto delta = points[j] - other.points[j];
                sum += dot(delta, delta);
            }
            return sum;
        }
    };
    const auto count = draft.guide_curve_count;
    float extent = 0.f;
    std::vector<Signature> signatures;
    signatures.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        const auto &curve = draft.curves[i];
        const auto path = std::span(draft.points).subspan(curve.points.first, curve.points.count);
        std::vector<float> stations(path.size());
        for (std::size_t j = 1; j < path.size(); ++j)
            stations[j] = stations[j - 1] + length(path[j].sample.position - path[j - 1].sample.position);
        Signature sign{};
        for (std::size_t j = 0; j < sign.points.size(); ++j) {
            const auto station = stations.back() * (float(j) + .26f) / (float(sign.points.size()) - .74f);
            const auto index = std::min<std::size_t>(stations.size() - 1,
                        std::lower_bound(stations.begin() + 1, stations.end(), station) - stations.begin());
            const auto u = (station - stations[index - 1]) / (stations[index] - stations[index - 1]);
            sign.points[j] = mix(path[index - 1].sample.position, path[index].sample.position, u);
            extent = std::max(extent, length(sign.points[j] - a.cranial.head_center));
        }
        sign.tier = curve.foreground_tier;
        sign.region = curve.updo_region;
        const auto tip = sign.points.back() - a.cranial.head_center;
        sign.side = std::abs(tip.y) < .32f * a.cranial.skull_radius ? 0 : tip.y > 0 ? 1 : -1;
        signatures.push_back(sign);
    }
    std::vector<LockId> lock_for_guide(count);
    float reach = .21f * a.cranial.skull_radius;
    // A tiny caller budget may be smaller than the number of distinct
    // tier/region/side tuples. Bound the radius search even in that case.
    for (;;) {
        const bool full_span = reach >= 2.f * extent;
        std::vector<std::size_t> exemplars;
        std::unordered_multimap<Cell, LockId, CellHash> grid;
        const auto inverse = 1.f / reach;
        for (std::size_t i = 0; i < count; ++i) {
            const auto &sign = signatures[i];
            const auto cell = cell_at(sign.points[2], inverse);
            auto best = LockId(-1);
            float score = reach * reach * 4;
            for (int z = -1; z <= 1; ++z)
                for (int y = -1; y <= 1; ++y)
                    for (int x = -1; x <= 1; ++x) {
                        const auto [begin, end] = grid.equal_range({cell.x + x, cell.y + y, cell.z + z});
                        for (auto it = begin; it != end; ++it) {
                            const auto &candidate = signatures[exemplars[it->second]];
                            if (candidate.tier != sign.tier || candidate.region != sign.region || candidate.side != sign.side)
                                continue;
                            const float distance = sign.distance_squared(candidate);
                            if (distance < score) {
                                score = distance;
                                best = it->second;
                            }
                        }
                    }
            if (best < 0) {
                best = LockId(exemplars.size());
                exemplars.push_back(i);
                if (!full_span && exemplars.size() > limit)
                    break; // Further insertions cannot bring this pass under budget.
                grid.emplace(cell, best);
            }
            lock_for_guide[i] = best;
        }
        if (exemplars.size() <= limit)
            break;
        if (full_span) {
            // Merge entire groups, preserving the closest available semantic
            // match. Never discard a guide or change a render's donor.
            std::vector<LockId> remap(exemplars.size());
            std::iota(remap.begin(), remap.end(), 0);
            for (std::size_t k = limit; k < exemplars.size(); ++k) {
                const auto &x = signatures[exemplars[k]];
                std::pair<int, float> best{4, INFINITY};
                for (unsigned j = 0; j < limit; ++j) {
                    const auto &y = signatures[exemplars[j]];
                    const int differences = (x.tier != y.tier) + (x.region != y.region) + (x.side != y.side);
                    const std::pair score{differences, x.distance_squared(y)};
                    if (score < best) {
                        best = score;
                        remap[k] = LockId(j);
                    }
                }
            }
            for (auto &id : lock_for_guide)
                id = remap[id];
            break;
        }
        reach *= 1.24f;
    }
    for (auto &curve : draft.curves)
        curve.lock_id = lock_for_guide[curve.guide_curve_index];
}
} // namespace

void geodesic_detail::group_motion_locks(const SourceAnalysis &a, GroomDraft &draft) {
    cluster_motion_locks(a, draft, 768);
}

void motion_detail::enforce_motion_lock_budget(const SourceAnalysis &a, GroomDraft &draft, unsigned limit) {
    const auto guides = std::span(draft.curves).first(draft.guide_curve_count);
    if (std::ranges::any_of(guides, [limit](const auto &g) { return unsigned(g.lock_id) >= limit; }))
        cluster_motion_locks(a, draft, limit);
}


} // namespace mtg
