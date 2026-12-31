#include "card_ribbon_locks.hpp"

#if defined(MTG_BUILD_CARDS_V2)

#include "structural_evidence.hpp"
#include "card_vroid_v3.hpp"

#include <fstream>
#include <filesystem>
#include <iomanip>
#include <locale>

#include <array>
#include <cstdio>
#include <cstdlib>
#include <iterator>
#include <limits>
#include <map>
#include <numeric>
#include <queue>
#include <tuple>
#include <utility>

namespace mtg {
namespace {
using namespace structural_math;
using Index = std::int32_t;
constexpr float infinity = std::numeric_limits<float>::infinity();
constexpr std::size_t min_track_faces = 16;
constexpr unsigned slice_count = 25;

float distance(Vec3f a, Vec3f b) { return length(b - a); }
Vec3f lerp(Vec3f a, Vec3f b, float t) { return a + (b - a) * t; }
Vec3f reject_axis(Vec3f v, Vec3f axis) { return v - axis * dot(v, axis); }

struct Partition {
    std::vector<Index> parent;
    std::vector<std::uint8_t> rank, parity;

    explicit Partition(std::size_t count) : parent(count), rank(count), parity(count) {
        std::iota(parent.begin(), parent.end(), 0);
    }
    Index root(Index i) {
        if (parent[i] != i) {
            const Index previous = parent[i];
            parent[i] = root(previous);
            parity[i] ^= parity[previous];
        }
        return parent[i];
    }
    // A true flip means that the incident input windings differ.
    bool join(Index a, Index b, bool flip = false) {
        const Index ra = root(a), rb = root(b);
        const auto relation = std::uint8_t(parity[a] ^ parity[b] ^ std::uint8_t(flip));
        if (ra == rb)
            return relation == 0;
        if (rank[ra] < rank[rb] || (rank[ra] == rank[rb] && ra > rb)) {
            parent[ra] = rb;
            parity[ra] = relation;
            if (rank[ra] == rank[rb])
                ++rank[rb];
        } else {
            parent[rb] = ra;
            parity[rb] = relation;
            if (rank[ra] == rank[rb])
                ++rank[ra];
        }
        return true;
    }
};

struct FaceGeometry {
    Vec3f center, axis;
};

struct Edge {
    VertexId lo, hi;
    HalfEdgeId slot; // 3 * face + opposite corner.
    bool forward;
};

struct Valley {
    Edge a, b;
    Vec3f axis;
    float length;
    Index run{};
};

class IncidenceGraph {
public:
    IncidenceGraph(const SourceAnalysis&, RibbonLockParseResult&);

    const SourceAnalysis& source;
    std::vector<HalfEdgeId> twin;
    std::vector<std::uint8_t> reversed;
    std::vector<FaceId> eligible;
    std::vector<Valley> valleys;
    double total_area{};

private:
    std::vector<FaceGeometry> geometry;
    Partition winding;

    void link(Edge a, Edge b);
    float continuation(Edge a, Edge b, bool repaired = false) const;
    bool concave_join(Edge a, Edge b) const;
    void link_incidents(std::span<const Edge>, RibbonLockParseResult&);
    void join_or_cut_valleys(std::vector<Valley>&, RibbonLockParseResult&);
    void repair_gaps(std::span<const Edge>, RibbonLockParseResult&);
};

Vec3f input_edge(const CanonicalMesh& mesh, HalfEdgeId h, int offset) {
    return mesh.vertices[mesh.triangles[h / 3][(h % 3 + offset) % 3]];
}

void IncidenceGraph::link(Edge a, Edge b) {
    twin[a.slot] = b.slot;
    twin[b.slot] = a.slot;
}

float IncidenceGraph::continuation(Edge a, Edge b, bool repaired) const {
    const FaceId fa = a.slot / 3, fb = b.slot / 3;
    const auto& mesh = source.mesh;
    const Vec3f na = source.faces[fa].normal;
    const Vec3f nb = source.faces[fb].normal * (repaired ? -1.f : 1.f);
    const Vec3f edge_axis = unit(mesh.vertices[a.hi] - mesh.vertices[a.lo]);
    const Vec3f midpoint = (mesh.vertices[a.hi] + mesh.vertices[a.lo]) * .5f;
    const Vec3f sa = unit(reject_axis(input_edge(mesh, a.slot, 0) - midpoint, edge_axis));
    const Vec3f sb = unit(reject_axis(input_edge(mesh, b.slot, 0) - midpoint, edge_axis));
    const float normals = dot(na, nb);
    const float section = -dot(sa, sb);
    if (normals < .20f || section < .15f)
        return -infinity;
    const float flow = std::abs(dot(geometry[fa].axis, geometry[fb].axis));
    return .52f * normals + .30f * section + .18f * flow;
}

bool IncidenceGraph::concave_join(Edge a, Edge b) const {
    const auto& mesh = source.mesh;
    const Vec3f axis = unit(mesh.vertices[a.hi] - mesh.vertices[a.lo]);
    const Vec3f p = mesh.vertices[a.lo];
    const Vec3f sa = unit(reject_axis(input_edge(mesh, a.slot, 0) - p, axis));
    const Vec3f sb = unit(reject_axis(input_edge(mesh, b.slot, 0) - p, axis));
    const FaceId fa = a.slot / 3, fb = b.slot / 3;
    const auto na = source.faces[fa].normal, nb = source.faces[fb].normal;
    // A concave join puts each opposite corner in front of the other outward plane.
    if (dot(na, sb) < .26f || dot(nb, sa) < .26f || dot(sa, sb) > .22f)
        return false;
    // A transverse fold changes the lock direction itself. A longitudinal valley
    // has tracks running beside the crease on both incident sheets.
    return std::abs(dot(geometry[fa].axis, axis)) > .55f &&
           std::abs(dot(geometry[fb].axis, axis)) > .55f;
}

void IncidenceGraph::link_incidents(std::span<const Edge> edges, RibbonLockParseResult& result) {
    struct Match {
        std::size_t index{};
        float best{-infinity}, second{-infinity};
        void offer(std::size_t candidate, float score) {
            if (score > best) {
                second = best;
                best = score;
                index = candidate;
            } else if (score > second) {
                second = score;
            }
        }
    };
    // A very high multiplicity has no defensible local pairing and is left cut.
    // This bound also prevents a malformed single edge from causing quadratic work.
    if (edges.size() > 32) {
        ++result.split_junction_count;
        return;
    }
    std::array<Match, 32> matches;
    for (std::size_t a = 0; a < edges.size(); ++a) {
        for (std::size_t b = a + 1; b < edges.size(); ++b) {
            if (edges[a].forward == edges[b].forward)
                continue;
            const float score = continuation(edges[a], edges[b]);
            matches[a].offer(b, score);
            matches[b].offer(a, score);
        }
    }
    for (std::size_t a = 0; a < edges.size(); ++a) {
        const auto& first = matches[a];
        const auto b = first.index;
        const auto& second = matches[b];
        if (a < b && second.index == a && first.best >= .55f &&
            first.best - first.second > .07f && second.best - second.second > .07f &&
            winding.join(edges[a].slot / 3, edges[b].slot / 3))
            link(edges[a], edges[b]);
    }
    ++result.split_junction_count;
}

void IncidenceGraph::join_or_cut_valleys(std::vector<Valley>& candidates, RibbonLockParseResult& result) {
    Partition runs(candidates.size());
    std::vector<std::vector<Index>> incident(source.mesh.vertices.size());
    for (Index i = 0; i < std::ssize(candidates); ++i) {
        incident[candidates[i].a.lo].push_back(i);
        incident[candidates[i].a.hi].push_back(i);
    }
    for (VertexId vertex = 0; vertex < std::ssize(incident); ++vertex) {
        const auto& fan = incident[vertex];
        // Orient each run so that the two incidence sides stay consistent
        // as the crease passes through vertices in arbitrary index order.
        if (fan.size() == 2 && std::abs(dot(candidates[fan[0]].axis, candidates[fan[1]].axis)) >= .65f) {
            const bool same_end = (candidates[fan[0]].a.lo == vertex) == (candidates[fan[1]].a.lo == vertex);
            runs.join(fan[0], fan[1], same_end);
        }
    }
    std::vector<int> count(candidates.size());
    std::vector<float> length_sum(candidates.size());
    for (Index i = 0; i < std::ssize(candidates); ++i) {
        const Index root = runs.root(i);
        ++count[root];
        length_sum[root] += candidates[i].length;
    }
    for (Index i = 0; i < std::ssize(candidates); ++i) {
        auto& v = candidates[i];
        const Index root = runs.root(i);
        if (count[root] >= 3 && length_sum[root] >= .11f * source.cranial.skull_radius) {
            v.run = root;
            if (v.a.forward == bool(runs.parity[i]))
                std::swap(v.a, v.b);
            valleys.push_back(v);
        } else {
            winding.join(v.a.slot / 3, v.b.slot / 3);
            link(v.a, v.b);
        }
    }
    result.valley_cut_count = std::uint32_t(valleys.size());
}

void IncidenceGraph::repair_gaps(std::span<const Edge> boundaries, RibbonLockParseResult& result) {
    struct End {
        Edge edge;
        Vec3f midpoint, start, finish, inwards;
        float width;
    };
    // Exact duplicate vertices have already joined through their position keys.
    // Reconnect only short gaps across almost coincident transverse rims.
    const float radius = source.cranial.skull_radius;
    const float reach = .018f * radius;
    using Cell = std::array<std::int64_t, 3>;
    const auto cell = [reach](Vec3f p) {
        return Cell{std::int64_t(std::floor(double(p.x) / reach)),
                    std::int64_t(std::floor(double(p.y) / reach)),
                    std::int64_t(std::floor(double(p.z) / reach))};
    };
    std::map<Cell, std::vector<std::size_t>> grid;
    std::vector<End> ends;
    for (const auto edge : boundaries) {
        const auto start = input_edge(source.mesh, edge.slot, 1);
        const auto finish = input_edge(source.mesh, edge.slot, 2);
        const float width = distance(start, finish);
        if (width < reach * .75f)
            continue;
        const auto midpoint = (start + finish) * .5f;
        const auto inward = unit(reject_axis(geometry[edge.slot / 3].center - midpoint, unit(finish - start)));
        // Avoid rejoining a longitudinal boundary between adjacent locks.
        if (std::abs(dot(geometry[edge.slot / 3].axis, inward)) < .60f)
            continue;
        grid[cell(midpoint)].push_back(ends.size());
        ends.push_back({edge, midpoint, start, finish, inward, width});
    }
    std::vector<std::size_t> best(ends.size(), ends.size());
    for (std::size_t i = 0; i < ends.size(); ++i) {
        const auto& a = ends[i];
        const auto c = cell(a.midpoint);
        float first = infinity, second = infinity;
        std::size_t closest = ends.size();
        for (int x = -1; x <= 1; ++x) for (int y = -1; y <= 1; ++y) for (int z = -1; z <= 1; ++z) {
            const auto group = grid.find({c[0] + x, c[1] + y, c[2] + z});
            if (group == grid.end() || group->second.size() > 32)
                continue;
            for (const auto j : group->second) {
                const auto& b = ends[j];
                const FaceId fa = a.edge.slot / 3, fb = b.edge.slot / 3;
                if (fa == fb || winding.root(fa) == winding.root(fb) || dot(a.inwards, b.inwards) > -.77f ||
                    dot(source.faces[fa].normal, source.faces[fb].normal) < .86f)
                    continue;
                const float gap = std::max(distance(a.start, b.finish), distance(a.finish, b.start));
                if (gap > std::min(reach, .23f * std::min(a.width, b.width)))
                    continue;
                const auto advance = b.midpoint - a.midpoint;
                if (dot(advance, a.inwards) > .10f * reach || dot(advance, b.inwards) < -.10f * reach ||
                    length(reject_axis(advance, a.inwards)) > .55f * reach)
                    continue;
                if (gap < first) {
                    second = first;
                    first = gap;
                    closest = j;
                } else {
                    second = std::min(second, gap);
                }
            }
        }
        if (second - first > .18f * reach)
            best[i] = closest;
    }
    for (std::size_t i = 0; i < ends.size(); ++i) {
        const auto j = best[i];
        if (j <= i || j == ends.size() || best[j] != i)
            continue;
        const auto a = ends[i].edge, b = ends[j].edge;
        if (winding.join(a.slot / 3, b.slot / 3)) {
            link(a, b);
            ++result.reconnected_edge_count;
        }
    }
}

IncidenceGraph::IncidenceGraph(const SourceAnalysis& s, RibbonLockParseResult& result)
    : source(s), twin(3 * s.mesh.triangles.size(), invalid_id), reversed(s.mesh.triangles.size()),
      geometry(s.mesh.triangles.size()), winding(s.mesh.triangles.size()) {
    // analyze_source already built the exact canonical representatives. Reuse
    // that equivalence relation while retaining our own full directed incidence.
    const auto& representative = s.topology.welded_vertex;
    std::vector<Edge> incidence;
    incidence.reserve(twin.size());
    for (FaceId f = 0; f < std::ssize(s.mesh.triangles); ++f) {
        const auto& t = s.mesh.triangles[f];
        const auto& info = s.faces[f];
        if (info.classification == FaceClass::degenerate || info.classification == FaceClass::mannequin ||
            info.classification == FaceClass::neck_plug || info.classification == FaceClass::accessory)
            continue;
        eligible.push_back(f);
        total_area += .5 * info.twice_area;
        auto& g = geometry[f];
        g.center = (s.mesh.vertices[t[0]] + s.mesh.vertices[t[1]] + s.mesh.vertices[t[2]]) * (1.f / 3.f);
        for (int k = 0; k < 3; ++k) {
            const auto a = representative[t[(k + 1) % 3]], b = representative[t[(k + 2) % 3]];
            incidence.push_back({std::min(a, b), std::max(a, b), 3 * f + k, a < b});
            const auto edge = s.mesh.vertices[t[(k + 2) % 3]] - s.mesh.vertices[t[(k + 1) % 3]];
            if (dot(edge, edge) > dot(g.axis, g.axis))
                g.axis = edge;
        }
        g.axis = unit(g.axis);
    }
    std::ranges::sort(incidence, {}, [](const Edge& e) { return std::tie(e.lo, e.hi, e.slot); });
    std::vector<Edge> boundaries;
    std::vector<Valley> candidates;
    std::vector<std::array<Edge, 2>> same_direction;
    for (std::size_t i = 0; i < incidence.size();) {
        const auto a = incidence[i];
        std::size_t end = i + 1;
        while (end < incidence.size() && incidence[end].lo == a.lo && incidence[end].hi == a.hi)
            ++end;
        if (end - i == 1) {
            boundaries.push_back(a);
        } else if (end - i == 2) {
            const auto b = incidence[i + 1];
            if (a.forward == b.forward) {
                if (continuation(a, b, true) > .82f)
                    same_direction.push_back({a, b});
            } else if (concave_join(a, b)) {
                const auto delta = s.mesh.vertices[a.hi] - s.mesh.vertices[a.lo];
                candidates.push_back({a, b, unit(delta), length(delta)});
            } else {
                winding.join(a.slot / 3, b.slot / 3);
                link(a, b);
            }
        } else {
            link_incidents(std::span(incidence).subspan(i, end - i), result);
        }
        i = end;
    }
    join_or_cut_valleys(candidates, result);
    for (const auto& pair : same_direction) {
        const auto a = pair[0], b = pair[1];
        if (winding.join(a.slot / 3, b.slot / 3, true)) {
            link(a, b);
            ++result.winding_repair_count;
        }
    }
    repair_gaps(boundaries, result);
    for (const FaceId face : eligible) {
        winding.root(face);
        reversed[face] = winding.parity[face];
    }
}

struct Neighbor {
    Index vertex;
    float cost;
};

class TrackMesh {
public:
    TrackMesh(const IncidenceGraph&, std::span<const FaceId>);

    const IncidenceGraph& graph;
    const std::span<const FaceId> faces;
    std::vector<Triangle> triangles;
    std::vector<std::array<Index, 3>> adjacent;
    std::vector<Vec3f> vertices;
    std::vector<std::vector<Neighbor>> edges;

    std::vector<float> distances(std::span<const Index> seeds) const;
};

TrackMesh::TrackMesh(const IncidenceGraph& g, std::span<const FaceId> face_ids)
    : graph(g), faces(face_ids), triangles(faces.size()), adjacent(faces.size()) {
    Partition fan(3 * faces.size());
    const auto& mesh = g.source.mesh;
    for (Index f = 0; f < std::ssize(faces); ++f) {
        for (int k = 0; k < 3; ++k) {
            adjacent[f][k] = invalid_id;
            const HalfEdgeId h = g.twin[3 * faces[f] + k];
            if (h < 0)
                continue;
            const auto other = std::lower_bound(faces.begin(), faces.end(), h / 3);
            if (other == faces.end() || *other != h / 3)
                continue;
            const Index neighbor = Index(other - faces.begin());
            adjacent[f][k] = neighbor * 3 + h % 3;
            if (f >= neighbor)
                continue;
            const bool same_direction = g.reversed[faces[f]] != g.reversed[faces[neighbor]];
            for (int j = 1; j <= 2; ++j) {
                const int corner = (k + j) % 3;
                const int counterpart = (h % 3 + (same_direction ? j : 3 - j)) % 3;
                const auto& weld = g.source.topology.welded_vertex;
                if (weld[mesh.triangles[faces[f]][corner]] == weld[mesh.triangles[faces[neighbor]][counterpart]])
                    fan.join(3 * f + corner, 3 * neighbor + counterpart);
            }
        }
    }
    // The local corner fans keep coincident sheets topologically distinct even
    // when they wrap back through the same welded vertex within one track.
    std::vector<Index> ids(3 * faces.size(), invalid_id);
    for (Index f = 0; f < std::ssize(faces); ++f) {
        for (int k = 0; k < 3; ++k) {
            auto& id = ids[fan.root(3 * f + k)];
            if (id < 0) {
                id = Index(vertices.size());
                vertices.push_back(mesh.vertices[mesh.triangles[faces[f]][k]]);
            }
            triangles[f][k] = id;
        }
    }
    edges.resize(vertices.size());
    const auto connect = [&](Index a, Index b) {
        if (a == b)
            return;
        const float cost = distance(vertices[a], vertices[b]);
        edges[a].push_back({b, cost});
        edges[b].push_back({a, cost});
    };
    for (Index f = 0; f < std::ssize(faces); ++f) {
        for (int k = 0; k < 3; ++k) {
            const Index h = adjacent[f][k];
            const int next = (k + 1) % 3, previous = (k + 2) % 3;
            connect(triangles[f][next], triangles[f][previous]);
            if (h >= 0 && f < h / 3) {
                const bool same_direction = g.reversed[faces[f]] != g.reversed[faces[h / 3]];
                connect(triangles[f][next], triangles[h / 3][(h % 3 + (same_direction ? 1 : 2)) % 3]);
                connect(triangles[f][previous], triangles[h / 3][(h % 3 + (same_direction ? 2 : 1)) % 3]);
            }
        }
    }
}

std::vector<float> TrackMesh::distances(std::span<const Index> seeds) const {
    using Visit = std::pair<float, Index>;
    std::priority_queue<Visit, std::vector<Visit>, std::greater<>> pending;
    std::vector<float> best(vertices.size(), infinity);
    for (const Index seed : seeds) {
        best[seed] = 0;
        pending.emplace(0.f, seed);
    }
    while (!pending.empty()) {
        const auto [dist, node] = pending.top();
        pending.pop();
        if (dist != best[node])
            continue;
        for (const auto edge : edges[node]) {
            const float candidate = dist + edge.cost;
            if (candidate < best[edge.vertex]) {
                best[edge.vertex] = candidate;
                pending.emplace(candidate, edge.vertex);
            }
        }
    }
    return best;
}

struct Crossing {
    Vec3f position, barycentric;
    int edge;
};

struct Segment {
    std::array<Crossing, 2> endpoints;
    Index local_face;
    float length;
};

struct Contour {
    std::vector<Segment> segments;
    Vec3f center, surface_normal;
    float length{};
};

std::vector<Contour> contours_at(const TrackMesh& track, std::span<const float> coordinate, float level) {
    std::vector<Index> face_segment(track.faces.size(), invalid_id);
    std::vector<Segment> segments;
    const auto& source = track.graph.source;
    for (Index f = 0; f < std::ssize(track.faces); ++f) {
        const auto& triangle = track.triangles[f];
        std::array<Crossing, 2> crossings;
        unsigned count = 0;
        for (int k = 0; k < 3; ++k) {
            const int a = (k + 1) % 3, b = (k + 2) % 3;
            const float u = coordinate[triangle[a]], v = coordinate[triangle[b]];
            if ((u < level) == (v < level))
                continue;
            const float t = (level - u) / (v - u);
            std::array<float, 3> bary{};
            bary[a] = 1.f - t;
            bary[b] = t;
            crossings[count++] = {lerp(track.vertices[triangle[a]], track.vertices[triangle[b]], t),
                                  {bary[0], bary[1], bary[2]}, k};
        }
        if (count == 2) {
            face_segment[f] = Index(segments.size());
            // Retain zero-length links at level-set vertices. They contribute
            // no measure, but preserve the chosen sheet's corner fans.
            segments.push_back({crossings, f, distance(crossings[0].position, crossings[1].position)});
        }
    }
    Partition components(segments.size());
    for (Index i = 0; i < std::ssize(segments); ++i) {
        const auto& segment = segments[i];
        for (const auto& point : segment.endpoints) {
            const Index other = track.adjacent[segment.local_face][point.edge];
            if (other < 0)
                continue;
            const Index next = face_segment[other / 3];
            if (next < 0)
                continue;
            const auto& endpoints = segments[next].endpoints;
            if (endpoints[0].edge == other % 3 || endpoints[1].edge == other % 3)
                components.join(i, next);
        }
    }
    std::vector<Contour> result;
    std::vector<Index> ids(segments.size(), invalid_id);
    for (Index i = 0; i < std::ssize(segments); ++i) {
        auto& id = ids[components.root(i)];
        if (id < 0) {
            id = Index(result.size());
            result.emplace_back();
        }
        auto& contour = result[id];
        const auto& segment = segments[i];
        const FaceId f = track.faces[segment.local_face];
        const float weight = segment.length;
        contour.center = contour.center + (segment.endpoints[0].position + segment.endpoints[1].position) * (.5f * weight);
        contour.surface_normal = contour.surface_normal + source.faces[f].normal * (track.graph.reversed[f] ? -weight : weight);
        contour.length += weight;
        contour.segments.push_back(segment);
    }
    std::erase_if(result, [](const Contour& c) { return !(c.length > 1e-10f); });
    for (auto& contour : result) {
        contour.center = contour.center * (1.f / contour.length);
        contour.surface_normal = contour.surface_normal * (1.f / contour.length);
    }
    return result;
}

struct SectionTrack {
    std::vector<Contour> sections;
    float coherence{};
};

// Find a single section sequence connected within successive scalar slabs.
// A shortcut through a different wrap outside the slab cannot join two cuts.
std::optional<SectionTrack> follow_sections(const TrackMesh& track, std::span<const float> coordinate,
                                            float first = .035f, bool compact = false) {
    constexpr float last = .965f;
    std::array<std::vector<Contour>, slice_count> layers;
    std::array<float, slice_count> levels;
    std::array<float, slice_count> totals{};
    for (unsigned i = 0; i < slice_count; ++i) {
        levels[i] = std::lerp(first, last, float(i) / float(slice_count - 1));
        layers[i] = contours_at(track, coordinate, levels[i]);
        if (compact && layers[i].size() > 1) {
            // A short lobe can have fragmented cuts at contacts. The caller
            // has already bounded its entire domain to one measured island.
            auto pieces = std::move(layers[i]);
            auto &whole = layers[i].emplace_back();
            for (auto &piece : pieces) {
                whole.center = whole.center + piece.center * piece.length;
                whole.surface_normal = whole.surface_normal + piece.surface_normal * piece.length;
                whole.length += piece.length;
                whole.segments.insert(whole.segments.end(), piece.segments.begin(), piece.segments.end());
            }
            whole.center = whole.center * (1.f / whole.length);
            whole.surface_normal = whole.surface_normal * (1.f / whole.length);
        }
        if (layers[i].empty() || layers[i].size() > 64)
            return std::nullopt;
        for (const auto& c : layers[i])
            totals[i] += c.length;
    }
    if (compact) {
        SectionTrack result;
        result.coherence = 1.f;
        for (auto &layer : layers)
            result.sections.push_back(std::move(layer.front()));
        return result;
    }
    struct Step {
        double score{-std::numeric_limits<double>::infinity()};
        Index previous{invalid_id};
    };
    std::array<std::vector<Step>, slice_count> steps;
    steps[0].resize(layers[0].size());
    for (Index i = 0; i < std::ssize(layers[0]); ++i)
        steps[0][i].score = layers[0][i].length / totals[0];
    std::vector<Index> slab(track.faces.size());
    std::vector<Index> queue;
    for (unsigned slice = 1; slice < slice_count; ++slice) {
        auto& choices = steps[slice];
        choices.resize(layers[slice].size());
        std::fill(slab.begin(), slab.end(), invalid_id);
        for (Index f = 0; f < std::ssize(track.faces); ++f) {
            const auto& t = track.triangles[f];
            const auto [lo, hi] = std::minmax({coordinate[t[0]], coordinate[t[1]], coordinate[t[2]]});
            if (hi >= levels[slice - 1] && lo < levels[slice])
                slab[f] = f;
        }
        for (Index f = 0; f < std::ssize(track.faces); ++f) {
            if (slab[f] != f)
                continue;
            queue.clear();
            queue.push_back(f);
            for (std::size_t i = 0; i < queue.size(); ++i) {
                const Index face = queue[i];
                const auto crosses_slab = [&](Index face, int edge) {
                    const auto& t = track.triangles[face];
                    const float a = coordinate[t[(edge + 1) % 3]], b = coordinate[t[(edge + 2) % 3]];
                    return std::max(a, b) >= levels[slice - 1] && std::min(a, b) < levels[slice];
                };
                for (int edge = 0; edge < 3; ++edge) {
                    const Index h = track.adjacent[face][edge];
                    if (h < 0 || h / 3 == f || slab[h / 3] != h / 3 ||
                        !crosses_slab(face, edge) || !crosses_slab(h / 3, h % 3))
                        continue;
                    slab[h / 3] = f;
                    queue.push_back(h / 3);
                }
            }
        }
        // Multiple contours sharing a slab compete, with transverse coverage
        // and continuity scored independently of mesh indexing order.
        const auto& prior = layers[slice - 1];
        std::vector<std::vector<Index>> upstream(track.faces.size());
        for (Index k = 0; k < std::ssize(prior); ++k) {
            const Index group = slab[prior[k].segments.front().local_face];
            if (group >= 0 && std::isfinite(steps[slice - 1][k].score))
                upstream[group].push_back(k);
        }
        for (Index k = 0; k < std::ssize(layers[slice]); ++k) {
            const auto& current = layers[slice][k];
            const Index group = slab[current.segments.front().local_face];
            if (group < 0)
                continue;
            for (const Index candidate : upstream[group]) {
                const auto& previous = prior[candidate];
                const float scale = .5f * (current.length + previous.length);
                const double jump = distance(current.center, previous.center) / scale;
                const double score = steps[slice - 1][candidate].score + current.length / totals[slice] - .06 * jump;
                if (score > choices[k].score)
                    choices[k] = {score, candidate};
            }
        }
    }
    const auto best = std::ranges::max_element(steps.back(), {}, &Step::score);
    if (!std::isfinite(best->score))
        return std::nullopt;
    Index index = Index(best - steps.back().begin());
    SectionTrack result;
    result.sections.resize(slice_count);
    for (unsigned i = slice_count; i-- > 0;) {
        auto& contour = layers[i][index];
        result.coherence += (contour.length / totals[i]) / float(slice_count);
        result.sections[i] = std::move(contour);
        index = steps[i][index].previous;
    }
    return result;
}

struct Attachment {
    ScalpPin pin;
    float distance{infinity};
    float score{};
};

Attachment attachment_at(const SourceAnalysis& source, Vec3f p) {
    const auto& skull = source.cranial;
    const float radius = skull.skull_radius;
    if (source.scalp.is_explicit) {
        const auto hit = project_explicit_scalp(source.scalp, p, .62f * radius);
        if (!hit)
            return {};
        return {hit->pin, hit->distance, 1.f - hit->distance / (.62f * radius)};
    }
    const auto rel = p - skull.head_center;
    const auto scales = skull.head_radii;
    const Vec3f q{rel.x / scales.x, rel.y / scales.y, rel.z / scales.z};
    const float level = length(q);
    // The ellipsoid supports crown and temple attachment. Its lower
    // hemisphere alone cannot certify an attachment to the jaw or neck.
    const float core_dist = level > 0.f ? length(rel) * std::abs(1.f - 1.f / level) : radius;
    const auto pin = pin_to_scalp(source.scalp, p);
    const float scalp_dist = pin ? distance(scalp_pin_position(source.scalp, *pin), p) : infinity;
    const float roof_score = rel.z >= -.12f * radius ? 1.f - core_dist / (.65f * radius) : 0.f;
    const float scalp_score = 1.f - scalp_dist / (.73f * radius);
    if (scalp_score >= roof_score && scalp_score > 0.f)
        return {*pin, scalp_dist, scalp_score};
    return {{}, core_dist, std::max(roof_score, 0.f)};
}

struct AxialField {
    std::vector<float> coordinate;
    Index start, finish;
    float span;
};

AxialField axial_field(const TrackMesh& track, Index root_seed = invalid_id, Index tip_seed = invalid_id) {
    const auto farthest = [](const auto& d) { return Index(std::max_element(d.begin(), d.end()) - d.begin()); };
    constexpr Index initial = 0;
    const Index start = root_seed >= 0 ? root_seed : farthest(track.distances(std::span(&initial, 1)));
    const auto from_start = track.distances(std::span(&start, 1));
    const Index finish = tip_seed >= 0 ? tip_seed : farthest(from_start);
    const auto from_finish = track.distances(std::span(&finish, 1));
    const float span = from_start[finish];
    if (!(span > 0.f && std::isfinite(span)))
        return {{}, start, finish, 0.f};
    // The distance difference has fixed endpoints even when folded faces are
    // nearby in 3D. The narrow end bands remove diagonal corner bias.
    std::vector<Index> start_band, finish_band;
    const float root_band = std::min(.045f * span, .20f * track.graph.source.cranial.skull_radius);
    for (Index i = 0; i < std::ssize(from_start); ++i) {
        if (from_start[i] <= root_band)
            start_band.push_back(i);
        if (from_finish[i] <= .045f * span)
            finish_band.push_back(i);
    }
    auto a = track.distances(start_band);
    const auto b = track.distances(finish_band);
    const float lo = a[start] - b[start];
    const float hi = a[finish] - b[finish];
    if (hi <= lo)
        return {{}, start, finish, span};
    for (Index i = 0; i < std::ssize(a); ++i)
        a[i] = std::clamp((a[i] - b[i] - lo) / (hi - lo), 0.f, 1.f);
    return {std::move(a), start, finish, span};
}

Vec3f transport(Vec3f normal, Vec3f old_tangent, Vec3f tangent) {
    const auto axis = cross(old_tangent, tangent);
    const float cosine = dot(old_tangent, tangent);
    // The caller rejects a near-reversal before applying the minimal rotation.
    return unit(reject_axis(normal + cross(axis, normal) +
                           cross(axis, cross(axis, normal)) * (1.f / (1.f + cosine)), tangent));
}

// For closed sections the signed triangle normals can cancel. Their contour
// still supplies a measured width axis when its transverse covariance has a
// distinct major eigenvector. Use the carried frame as the sign reference.
Vec3f section_normal(const Contour& section, Vec3f tangent, Vec3f reference, bool initial) {
    const Vec3f normal = unit(reference);
    const Vec3f lateral = cross(tangent, normal);
    double xx = 0., xy = 0., yy = 0.;
    for (const auto& segment : section.segments) {
        const auto a = segment.endpoints[0].position - section.center;
        const auto b = segment.endpoints[1].position - section.center;
        const float x0 = dot(a, lateral), x1 = dot(b, lateral);
        const float y0 = dot(a, normal), y1 = dot(b, normal);
        const double weight = double(segment.length) / 6.;
        xx += weight * (2. * (x0 * x0 + x1 * x1) + 2. * x0 * x1);
        xy += weight * (2. * (x0 * y0 + x1 * y1) + x0 * y1 + x1 * y0);
        yy += weight * (2. * (y0 * y0 + y1 * y1) + 2. * y0 * y1);
    }
    const double anisotropy = std::hypot(xx - yy, 2. * xy);
    if (anisotropy <= .20 * (xx + yy))
        return normal;
    const float angle = .5f * float(std::atan2(2. * xy, xx - yy));
    const float correction = initial ? angle : std::clamp(angle, -.42f, .42f);
    const Vec3f adjusted = normal * std::cos(correction) - lateral * std::sin(correction);
    // A nearly perpendicular initial axis has no stable outward sign.
    return initial && std::abs(dot(adjusted, normal)) < .08f ? normal : adjusted;
}

SurfaceRef vertex_witness(const TrackMesh& mesh, Index vertex) {
    constexpr std::array<Vec3f, 3> corners{{{1, 0, 0}, {0, 1, 0}, {0, 0, 1}}};
    for (Index i = 0; i < std::ssize(mesh.triangles); ++i)
        for (int k = 0; k < 3; ++k)
            if (mesh.triangles[i][k] == vertex)
                return {mesh.faces[i], corners[k]};
    return {};
}

void measure_section(const TrackMesh& mesh, const Contour& contour, RibbonLockStation& station) {
    float nearest = infinity;
    float lo = infinity, hi = -infinity;
    auto& rails = station.outer_rails;
    for (const auto& segment : contour.segments) {
        const auto& a = segment.endpoints[0];
        const auto& b = segment.endpoints[1];
        for (const Vec3f p : {a.position, b.position}) {
            const auto offset = p - station.position;
            const float width = dot(offset, station.binormal);
            const float depth = dot(offset, station.normal);
            if (width < lo) { lo = width; rails[0] = p; }
            if (width > hi) { hi = width; rails[2] = p; }
            station.half_width_left = std::max(station.half_width_left, -width);
            station.half_width_right = std::max(station.half_width_right, width);
            station.thickness_out = std::max(station.thickness_out, depth);
            station.thickness_in = std::max(station.thickness_in, -depth);
        }
        const auto delta = b.position - a.position;
        const float d2 = dot(delta, delta);
        const float t = d2 > 0.f ? std::clamp(dot(station.position - a.position, delta) / d2, 0.f, 1.f) : 0.f;
        const float d = distance(station.position, lerp(a.position, b.position, t));
        if (d < nearest) {
            nearest = d;
            station.surface = {mesh.faces[segment.local_face], lerp(a.barycentric, b.barycentric, t)};
        }
    }
    // Choose the raised exterior intersection within the central part of
    // this contour, not an unrelated surface or a thin lateral spike.
    const float mid = .5f * (lo + hi), span = hi - lo;
    float score = -infinity;
    for (const auto& segment : contour.segments) {
        const auto a = segment.endpoints[0].position, b = segment.endpoints[1].position;
        const float x = dot(a - station.position, station.binormal);
        const float dx = dot(b - a, station.binormal);
        for (const float t : {0.f, 1.f, std::abs(dx) > 1e-12f ? std::clamp((mid - x) / dx, 0.f, 1.f) : .5f}) {
            const float offset = std::abs(x + t * dx - mid);
            const auto p = lerp(a, b, t);
            const float rank = dot(p - station.position, station.normal) - .48f * offset - 3.f * std::max(0.f, offset - .24f * span);
            if (rank > score) { score = rank; rails[1] = p; }
        }
    }
    station.has_outer_rails = std::isfinite(score);
    station.raw_section_width = station.has_outer_rails ? distance(rails[0], rails[2]) : 0.f;
}

float width(const RibbonLockStation& p) { return p.half_width_left + p.half_width_right; }
float depth(const RibbonLockStation& p) { return p.thickness_out + p.thickness_in; }

struct RibbonSpline {
    std::vector<Vec3f> knots, second;

    // Natural cubic interpolation through the faired controls. The end
    // conditions let a crown underlap join the measured root with C2 continuity.
    explicit RibbonSpline(std::vector<Vec3f> controls)
        : knots(std::move(controls)), second(knots.size()) {
        std::vector<float> upper(knots.size());
        for (std::size_t i = 1; i + 1 < knots.size(); ++i) {
            const float inverse = 1.f / (4.f - upper[i - 1]);
            second[i] = ((knots[i + 1] - knots[i] * 2.f + knots[i - 1]) * 6.f - second[i - 1]) * inverse;
            upper[i] = inverse;
        }
        for (std::size_t i = knots.size() - 2; i > 0; --i)
            second[i] = second[i] - second[i + 1] * upper[i];
    }

    std::array<Vec3f, 2> evaluate(float t) const {
        const auto i = std::min(std::size_t(t), knots.size() - 2);
        const float b = t - float(i), a = 1.f - b;
        return {knots[i] * a + knots[i + 1] * b +
                    (second[i] * (a * a * a - a) + second[i + 1] * (b * b * b - b)) * (1.f / 6.f),
                knots[i + 1] - knots[i] +
                    (second[i] * (1.f - 3.f * a * a) + second[i + 1] * (3.f * b * b - 1.f)) * (1.f / 6.f)};
    }
};

struct Candidate { ParsedRibbonLock lock; double confidence; };

std::optional<Candidate> measure_track(const TrackMesh& track, AxialField field,
                                       bool scalp_seeded = false, const Attachment* chained = nullptr, bool compact = false,
                                       bool fixed_apex = false, bool recovery = false) {
    const auto& graph = track.graph;
    const auto& source = graph.source;
    const auto faces = track.faces;
    const float radius = source.cranial.skull_radius;
    if (field.coordinate.empty() || field.span < .18f * radius)
        return std::nullopt;
    const float first_cut = fixed_apex ? .012f : scalp_seeded ? std::clamp(.10f * radius / field.span, .008f, .035f) : .035f;
    auto path = follow_sections(track, field.coordinate, first_cut, compact);
    if (!path || path->coherence < (recovery ? .52f : fixed_apex ? .59f : .76f))
        return std::nullopt;
    auto& sections = path->sections;
    const auto end_support = [&](int index, int step) {
        std::pair<Attachment, int> best{attachment_at(source, sections[index].center), 0};
        for (int j = 1; j <= 2; ++j) {
            auto sample = attachment_at(source, sections[index + j * step].center);
            if (sample.score - .10f * j > best.first.score - .10f * best.second)
                best = {sample, j};
        }
        return best;
    };
    const auto start = end_support(0, 1), finish = end_support(slice_count - 1, -1);
    const float first_width = sections[0].length + sections[1].length + sections[2].length;
    const float last_width = sections[slice_count - 1].length + sections[slice_count - 2].length + sections[slice_count - 3].length;
    const float taper = (first_width - last_width) / (first_width + last_width);
    const float orientation = start.first.score - finish.first.score + .48f * taper;
    // A seeded chart still has to agree with the first recovered section.
    // A good scalp vertex on the side of a sheet is insufficient evidence.
    if (!chained && ((!scalp_seeded && std::abs(orientation) < .085f) ||
        (scalp_seeded && (orientation < .085f || start.first.score < .20f))))
        return std::nullopt;
    const bool reverse = !chained && orientation < 0.f;
    const auto [root, root_offset] = chained ? std::pair{*chained, 0} : reverse ? finish : start;
    if (root.score < .10f)
        return std::nullopt;
    if (reverse) {
        std::ranges::reverse(sections);
        std::swap(field.start, field.finish);
    }

    sections.erase(sections.begin(), sections.begin() + root_offset);
    const auto chart_tip = track.vertices[field.finish];
    auto stations = std::vector<RibbonLockStation>(sections.size());
    std::vector<float> widths, depths;
    double arc = 0.;
    Vec3f parallel_normal;
    float previous_roll = 0.f;
    for (std::size_t i = 0; i < sections.size(); ++i) {
        auto& p = stations[i];
        p.position = sections[i].center;
        const auto after = i + 1 < sections.size() ? sections[i + 1].center : fixed_apex ? chart_tip : p.position;
        const auto before = sections[i == 0 ? 0 : i - 1].center;
        const auto tangent = after - before;
        if (length(tangent) <= 1e-6f * radius)
            return std::nullopt;
        p.tangent = unit(tangent);
        if (i) {
            const auto& previous = stations[i - 1];
            const float step = distance(p.position, previous.position);
            if (step <= 1e-6f * radius || step > .17f * field.span || dot(previous.tangent, p.tangent) < -.75f)
                return std::nullopt;
            arc += step;
            p.curvature = distance(previous.tangent, p.tangent) / step;
            parallel_normal = transport(parallel_normal, previous.tangent, p.tangent);
        }
        p.arc_s = arc;
        const Vec3f radial = reject_axis(p.position - source.cranial.head_center, p.tangent);
        const Vec3f face_normal = reject_axis(sections[i].surface_normal, p.tangent);
        Vec3f normal = face_normal;
        if (i == 0) {
            if (length(normal) < .15f)
                normal = radial;
            if (length(normal) <= 1e-6f * radius)
                return std::nullopt;
            if (dot(normal, radial) < 0.f)
                normal = normal * -1.f;
            if (length(face_normal) < .62f)
                normal = section_normal(sections[i], p.tangent, normal, true);
            parallel_normal = unit(normal);
        } else {
            const auto carried = transport(stations[i - 1].normal, stations[i - 1].tangent, p.tangent);
            if (dot(normal, carried) < 0.f)
                normal = normal * -1.f;
            // A closed or thin near-zero-normal section uses the previous
            // frame. Measured sheet normals steer it without sign changes.
            const float strength = std::clamp(length(normal), 0.f, 1.f);
            normal = carried + normal * (.64f * strength);
            if (strength < .62f) {
                const auto measured_normal = section_normal(sections[i], p.tangent, normal, false);
                normal = unit(normal) + measured_normal * .6f;
            }
        }
        p.binormal = unit(cross(p.tangent, normal));
        p.normal = cross(p.binormal, p.tangent);
        float roll = std::atan2(dot(cross(parallel_normal, p.normal), p.tangent), dot(parallel_normal, p.normal));
        constexpr float tau = 6.2831853071795864769f;
        roll = previous_roll + std::remainder(roll - previous_roll, tau);
        p.roll = previous_roll = roll;
        measure_section(track, sections[i], p);
        if (i >= 3 && i + 3 < sections.size()) {
            widths.push_back(width(p));
            depths.push_back(depth(p));
        }
    }
    std::ranges::sort(widths);
    std::ranges::sort(depths);
    const auto mid = widths.size() / 2;
    const float median_width = widths[mid];
    const float aspect = float(arc) / median_width;
    const float thickness_ratio = depths[mid] / median_width;
    // Coherent plaits can pinch between successive lobes. Allow occasional
    // deeper waists only on anchored, elongated, volumetric ribbon tracks.
    const bool plait_waists = path->coherence >= .96f && root.score >= .55f && aspect >= 5.f &&
                             thickness_ratio >= .45f && thickness_ratio <= .90f;
    if (median_width <= .006f * radius ||
        (recovery ? (aspect < .85f || thickness_ratio > 1.6f || median_width > 1.25f * radius) : compact ? (aspect < .65f || thickness_ratio > 2.0f || median_width > 1.35f * radius) :
         (widths[1] < (plait_waists || chained ? .10f : .20f) * median_width ||
          widths[widths.size() - 2] > (chained ? 4.f : 2.8f) * median_width ||
          widths.front() < (plait_waists || chained ? .035f : .06f) * median_width ||
          aspect < (chained ? 1.75f : 2.35f) || thickness_ratio > 1.10f || median_width > .80f * radius)) ||
        arc < (recovery ? .25 : .45) * field.span || arc > (recovery ? 3.2 : 2.2) * field.span)
        return std::nullopt;

    ParsedRibbonLock lock;
    const Vec3f tip = chart_tip;
    const auto& last = stations.back();
    const auto& previous = stations[stations.size() - 2];
    const auto tip_step = tip - last.position;
    const float tip_gap = length(tip_step);
    const float end_taper = width(last) / median_width;
    const auto& distal = sections.back();
    const float rim_span = width(last);
    const float hem_slant = std::abs(dot(tip_step, last.tangent));
    if (!fixed_apex && end_taper >= .58f && width(last) >= .72f * width(previous) &&
        hem_slant <= .70f * rim_span && distal.length > 0.f)
        lock.terminal = RibbonTerminal::blunt;
    if (tip_gap > 1e-6f * radius && (fixed_apex ||
        (end_taper < .52f && width(last) <= 1.15f * width(previous) &&
         tip_gap <= .13 * arc && dot(tip_step, last.tangent) > .62f * tip_gap))) {
        RibbonLockStation apex;
        apex.position = tip;
        apex.outer_rails.fill(tip);
        apex.has_outer_rails = true;
        apex.tangent = unit(tip_step);
        apex.normal = transport(last.normal, last.tangent, apex.tangent);
        apex.binormal = cross(apex.tangent, apex.normal);
        apex.curvature = distance(last.tangent, apex.tangent) / tip_gap;
        apex.roll = last.roll;
        apex.surface = vertex_witness(track, field.finish);
        arc += tip_gap;
        apex.arc_s = arc;
        stations.push_back(apex);
        lock.has_terminal_apex = true;
        lock.terminal = RibbonTerminal::pointed;
    }
    if (fixed_apex && !lock.has_terminal_apex)
        return std::nullopt;
    const double metres_per_unit = source.frame.world_units_per_canonical_unit * source.frame.meters_per_world_unit;
    double previous_arc = -1.;
    for (auto& p : stations) {
        p.arc_u = p.arc_s / arc;
        p.arc_s *= metres_per_unit;
        if (!std::isfinite(p.arc_s) || p.arc_s <= previous_arc)
            return std::nullopt;
        previous_arc = p.arc_s;
    }
    lock.spine_pts = std::move(stations);
    lock.root_pin = root.pin;
    lock.owner_faces.assign(faces.begin(), faces.end());
    for (const FaceId face : faces)
        lock.lock_area += .5 * source.faces[face].twice_area;
    const double confidence = .44 * path->coherence + .22 * std::min(aspect / 5.f, 1.f) +
                              .20 * root.score + .14 * std::clamp(1.f - thickness_ratio, 0.f, 1.f);
    return Candidate{std::move(lock), confidence};
}

std::optional<Candidate> measure_track(const IncidenceGraph& graph, std::span<const FaceId> faces) {
    const TrackMesh track(graph, faces);
    auto field = axial_field(track);
    if (auto lock = measure_track(track, field))
        return lock;
    if (field.span < .40f * graph.source.cranial.skull_radius)
        return std::nullopt;
    // The geodesic diameter of a hooked or double-back track can have two
    // distal ends. Use an attached vertex as a proximal seed in this case.
    const auto from_start = track.distances(std::span(&field.start, 1));
    const auto from_finish = track.distances(std::span(&field.finish, 1));
    std::vector<std::pair<float, Index>> roots;
    for (Index i = 0; i < std::ssize(track.vertices); ++i) {
        const auto value = attachment_at(graph.source, track.vertices[i]);
        const float reach = std::max(from_start[i], from_finish[i]) / field.span;
        if (value.score >= .60f && reach >= .72f)
            roots.emplace_back(-(.67f * value.score + .33f * reach), i);
    }
    std::ranges::sort(roots);
    std::vector<Index> tested;
    for (const auto& [score, seed] : roots) {
        if (std::ranges::any_of(tested, [&](Index prior) {
                return distance(track.vertices[prior], track.vertices[seed]) < .19f * graph.source.cranial.skull_radius;
            }))
            continue;
        tested.push_back(seed);
        const auto seeded = axial_field(track, seed);
        if (auto lock = measure_track(track, seeded, true))
            return lock;
        if (tested.size() == 3)
            break;
    }
    return std::nullopt;
}

std::vector<std::vector<FaceId>> connected_tracks(const IncidenceGraph& graph) {
    std::vector<std::vector<FaceId>> tracks;
    std::vector<std::uint8_t> seen(graph.source.mesh.triangles.size());
    for (const FaceId seed : graph.eligible) {
        if (seen[seed])
            continue;
        auto& faces = tracks.emplace_back();
        faces.push_back(seed);
        seen[seed] = 1;
        for (std::size_t i = 0; i < faces.size(); ++i) {
            for (int k = 0; k < 3; ++k) {
                const auto h = graph.twin[3 * faces[i] + k];
                if (h >= 0 && !seen[h / 3]) {
                    seen[h / 3] = 1;
                    faces.push_back(h / 3);
                }
            }
        }
        std::ranges::sort(faces);
    }
    return tracks;
}

struct TrackBounds {
    Vec3f low, high, center;
};

TrackBounds track_bounds(const TrackMesh& track) {
    TrackBounds box{track.vertices.front(), track.vertices.front(), {}};
    for (const auto v : track.vertices) {
        box.low = {std::min(box.low.x, v.x), std::min(box.low.y, v.y), std::min(box.low.z, v.z)};
        box.high = {std::max(box.high.x, v.x), std::max(box.high.y, v.y), std::max(box.high.z, v.z)};
        box.center = box.center + v;
    }
    box.center = box.center * (1.f / float(track.vertices.size()));
    return box;
}

AxialField projected_field(const TrackMesh& track, Vec3f axis) {
    std::vector<float> coordinate;
    for (const auto v : track.vertices)
        coordinate.push_back(dot(v, axis));
    const auto [first, last] = std::ranges::minmax_element(coordinate);
    const float lo = *first, span = *last - lo;
    const auto start = Index(first - coordinate.begin()), finish = Index(last - coordinate.begin());
    if (!(span > 0.f))
        return {{}, start, finish, 0.f};
    for (auto &v : coordinate)
        v = (v - lo) / span;
    return {std::move(coordinate), start, finish, span};
}

struct TipPeak { Index vertex; float saddle; };


// Sweep superlevel sets of the root distance. Each component is born at a
// local maximum and dies at the highest pass to a higher maximum. A pair of
// nearby samples on the same tapered end has almost no persistence.
std::vector<TipPeak> tip_peaks(const TrackMesh& track, std::span<const float> root_distance) {
    std::vector<Index> order(track.vertices.size()), summit(track.vertices.size(), invalid_id);
    std::iota(order.begin(), order.end(), 0);
    std::ranges::sort(order, [&](Index a, Index b) {
        if (root_distance[a] != root_distance[b])
            return root_distance[a] > root_distance[b];
        return a < b;
    });
    Partition groups(order.size());
    std::vector<TipPeak> peaks;
    for (const Index v : order) {
        if (!std::isfinite(root_distance[v]))
            return {};
        summit[v] = v;
        for (const auto& edge : track.edges[v]) {
            if (summit[edge.vertex] < 0)
                continue;
            const auto a = groups.root(v), b = groups.root(edge.vertex);
            if (a == b)
                continue;
            const auto pa = summit[a], pb = summit[b];
            const bool a_first = root_distance[pa] > root_distance[pb] ||
                                 (root_distance[pa] == root_distance[pb] && pa < pb);
            const auto live = a_first ? pa : pb, dead = a_first ? pb : pa;
            if (root_distance[dead] > root_distance[v])
                peaks.push_back({dead, root_distance[v]});
            groups.join(a, b);
            summit[groups.root(v)] = live;
        }
    }
    const float radius = track.graph.source.cranial.skull_radius;
    const auto head = track.graph.source.cranial.head_center;
    const float reach = root_distance[order.front()];
    std::vector<TipPeak> result;
    for (const auto peak : peaks) {
        const float height = root_distance[peak.vertex];
        const float persistence = height - peak.saddle;
        const auto p = track.vertices[peak.vertex];
        // Frontal bangs on a fused full-head shell are naturally
        // shorter and more finely spaced than long back/side hair; evaluate them
        // against skull radius rather than full back-hair reach.
        const bool frontal_bang = (p.x - head.x) > .20f * radius &&
                                  p.z > head.z - .95f * radius &&
                                  p.z < head.z + .82f * radius;
        if (frontal_bang) {
            if (height < .40f * radius ||
                persistence < std::max(.065f * radius, .045f * height))
                continue;
        } else if (height < .22f * reach ||
                   persistence < std::max(.10f * radius, .055f * height)) {
            continue;
        }
        const auto& ring = track.edges[peak.vertex];
        if (std::ranges::any_of(ring, [&](Neighbor n) { return root_distance[n.vertex] >= height; }))
            continue;
        result.push_back(peak);
    }
    if (!result.empty()) {
        const auto fork = std::ranges::max_element(result, {}, &TipPeak::saddle);
        result.insert(result.begin(), {order.front(), fork->saddle});
    }
    return result;
}

std::vector<Candidate> split_tip_forks(const IncidenceGraph& graph, std::span<const FaceId> faces,
                                       const ParsedRibbonLock* parent, std::size_t max_tips,
                                       std::span<const float> edge_seam, const LockFieldPrior* prior) {
    if (faces.size() < 2 * min_track_faces)
        return {};
    const TrackMesh track(graph, faces);
    const auto& source = graph.source;
    const auto radius = source.cranial.skull_radius;
    const auto box = track_bounds(track);
    const auto head = source.cranial.head_center;
    const bool hanging = box.high.z - box.low.z > 3.f * radius &&
                         std::abs(box.center.y - head.y) > .85f * radius &&
                         (box.low.y - head.y) * (box.high.y - head.y) > 0.f;
    std::vector<FaceId> incident;
    if (prior) {
        incident.resize(track.vertices.size(), invalid_id);
        for (std::size_t i = 0; i < faces.size(); ++i)
            for (const auto v : track.triangles[i]) incident[v] = faces[i];
    }
    Index root = invalid_id;
    float best = infinity;
    for (Index i = 0; i < std::ssize(track.vertices); ++i) {
        const auto p = track.vertices[i];
        const auto support = attachment_at(source, p);
        if (support.score < .20f)
            continue;
        const float crown = std::max(0.f, box.high.z - p.z);
        const float emergence = parent ? distance(p, parent->spine_pts.front().position) : 0.f;
        float cost = .32f * radius * (1.f - support.score) + 1.5f * crown + .26f * emergence;
        if (prior) {
            const auto f = incident[i];
            if (f >= 0) {
                const auto& guide = prior->faces[f];
                cost += radius * guide.confidence * (guide.v_progress + .35f * guide.abs_u);
            }
        }
        if (cost < best) {
            best = cost;
            root = i;
        }
    }
    if (root < 0 && faces.size() >= 120) {
        // Lower hanging back/side layers tucked beneath upper hair have low
        // direct scalp attachment score; anchor them at their highest proximal vertex.
        float best_z = -infinity;
        for (Index i = 0; i < std::ssize(track.vertices); ++i) {
            if (track.vertices[i].z > best_z) {
                best_z = track.vertices[i].z;
                root = i;
            }
        }
    }
    if (root < 0)
        return {};
    const auto point_distance = track.distances(std::span(&root, 1));
    std::vector<Index> root_patch;
    for (Index i = 0; i < std::ssize(track.vertices); ++i)
        if (point_distance[i] <= .13f * radius)
            root_patch.push_back(i);
    const auto root_distance = track.distances(root_patch);
    auto peaks = tip_peaks(track, root_distance);
    const auto root_position = track.vertices[root];
    std::erase_if(peaks, [&](const TipPeak& peak) {
        const auto p = track.vertices[peak.vertex];
        // Broad upper-crown bumps are not distal tips.
        if (p.z > head.z + .85f * radius && distance(p, head) < 1.42f * radius)
            return true;
        if (p.z > root_position.z - .15f * radius && attachment_at(source, p).score > .38f)
            return true;
        const bool frontal_bang = (p.x - head.x) > .20f * radius &&
                                  p.z > head.z - .95f * radius &&
                                  p.z < head.z + .82f * radius;
        const auto neighborhood = track.distances(std::span(&peak.vertex, 1));
        Vec3f inward{};
        int samples = 0;
        for (Index v = 0; v < std::ssize(neighborhood); ++v) {
            const auto offset = track.vertices[v] - p;
            if (neighborhood[v] > .12f * radius && neighborhood[v] < .38f * radius && length(offset) > .01f * radius) {
                inward = inward + unit(offset);
                ++samples;
            }
        }
        const float min_align = frontal_bang ? .52f : .58f;
        return samples < 3 || length(inward) < min_align * float(samples);
    });
    // Rank by topological persistence, not global vertical height.
    std::ranges::sort(peaks, std::greater{}, [&](const TipPeak& peak) {
        return root_distance[peak.vertex] - peak.saddle;
    });
    std::vector<TipPeak> tips;
    for (const auto peak : peaks) {
        const auto p = track.vertices[peak.vertex];
        const bool p_front = (p.x - head.x) > .20f * radius && p.z > head.z - .95f * radius && p.z < head.z + .82f * radius;
        if (std::ranges::none_of(tips, [&](TipPeak other) {
                const auto q = track.vertices[other.vertex];
                const bool q_front = (q.x - head.x) > .20f * radius && q.z > head.z - .95f * radius && q.z < head.z + .82f * radius;
                const float min_sep = (p_front && q_front) ? .090f * radius : .13f * radius;
                return distance(p, q) < min_sep;
            }))
            tips.push_back(peak);
    }
    if (tips.size() > max_tips) tips.resize(max_tips);
    if (tips.size() < 2 || tips.size() > faces.size() / min_track_faces)
        return {};
    peaks = std::move(tips);

    // Grow disjoint connected tip basins on the face graph. Discount travel
    // along the root-distance gradient so an opposing tip cannot cheaply
    // capture a neighboring prong by crossing its width at the fork.
    using Visit = std::tuple<float, Index, Index>;
    std::priority_queue<Visit, std::vector<Visit>, std::greater<>> pending;
    std::vector<float> costs(faces.size(), infinity);
    std::vector<Index> owners(faces.size(), invalid_id);
    std::vector<Vec3f> centers(faces.size());
    std::vector<float> levels(faces.size());
    std::vector<std::vector<Index>> vertex_faces(track.vertices.size());
    std::vector<float> concavity(track.vertices.size());
    std::vector<Vec3f> vertex_normal(track.vertices.size());
    for (Index f = 0; f < std::ssize(faces); ++f) {
        const auto t = track.triangles[f];
        centers[f] = (track.vertices[t[0]] + track.vertices[t[1]] + track.vertices[t[2]]) * (1.f / 3.f);
        levels[f] = (root_distance[t[0]] + root_distance[t[1]] + root_distance[t[2]]) / 3.f;
        for (const auto v : t) {
            vertex_faces[v].push_back(f);
            vertex_normal[v] = vertex_normal[v] + source.faces[faces[f]].normal * source.faces[faces[f]].twice_area;
        }
    }
    // Smoothed signed Laplacian provides a soft barrier along curved valleys.
    for (Index v = 0; v < std::ssize(track.vertices); ++v) {
        if (track.edges[v].empty()) continue;
        Vec3f mean{};
        for (const auto& edge : track.edges[v]) mean = mean + track.vertices[edge.vertex];
        mean = mean * (1.f / float(track.edges[v].size()));
        concavity[v] = std::max(0.f, dot(mean - track.vertices[v], unit(vertex_normal[v])) / (.012f * radius));
    }
    for (int iteration = 0; iteration < 2; ++iteration) {
        const auto previous = concavity;
        for (Index v = 0; v < std::ssize(track.vertices); ++v) {
            if (track.edges[v].empty()) continue;
            float sum = 0.f;
            for (const auto& edge : track.edges[v]) sum += previous[edge.vertex];
            concavity[v] = .5f * (previous[v] + sum / float(track.edges[v].size()));
        }
    }
    for (Index i = 0; i < std::ssize(peaks); ++i) {
        const auto peak = peaks[i];

        for (const auto f : vertex_faces[peak.vertex]) {
            if (owners[f] >= 0)
                return {};
            // Compensate for unequal prong lengths along the shared stem.
            costs[f] = -.18f * root_distance[peak.vertex];
            owners[f] = i;
            pending.emplace(costs[f], i, f);
        }
    }
    std::vector<bool> settled(faces.size());
    while (!pending.empty()) {
        const auto [cost, owner, f] = pending.top();
        pending.pop();
        if (settled[f] || owners[f] != owner || costs[f] != cost)
            continue;
        settled[f] = true;
        for (int k = 0; k < 3; ++k) {
            const auto h = track.adjacent[f][k];
            if (h < 0)
                continue;
            const auto g = h / 3;
            const float step = distance(centers[f], centers[g]);
            const float axial = std::abs(levels[g] - levels[f]);
            const auto delta = centers[g] - centers[f];
            const auto n0 = source.faces[faces[f]].normal;
            const auto n1 = source.faces[faces[g]].normal;
            const auto other = track.triangles[g];
            const auto corner = int(h % 3);
            const float trough = .5f * (concavity[other[(corner + 1) % 3]] + concavity[other[(corner + 2) % 3]]);
            const float fold = (dot(delta, n0) > 0.f && dot(delta * -1.f, n1) > 0.f)
                ? std::max(0.f, 1.f - dot(n0, n1)) : 0.f;
            const float valley = std::clamp(trough + fold, 0.f, 2.f);
            const float seam = std::max(valley, edge_seam[3 * faces[f] + k]);
            const float barrier = 1.f + 18.f * seam * seam;
            float directional = std::max(.20f * step, step - .86f * axial);
            if (prior && step > 0.f) {
                const auto& guide = prior->faces[faces[f]];
                const auto& next = prior->faces[faces[g]];
                // The queue propagates from tips toward roots (against flow).
                const float along = std::max(0.f, -dot(delta * (1.f / step), guide.flow));
                const float penalty = std::max(0.f, next.v_progress - guide.v_progress);
                directional = std::lerp(directional, step * (1.f - .72f * along + 2.f * penalty), guide.confidence);
            }
            const float next = cost + directional * barrier + 1e-6f * radius;
            if (!settled[g] && next < costs[g]) {
                costs[g] = next;
                owners[g] = owner;
                pending.emplace(next, owner, g);
            }
        }
    }
    // Merge tiny basins across the weakest adjoining seam before fitting.
    std::vector<size_t> sizes(peaks.size());
    for (Index owner : owners) if (owner >= 0) ++sizes[owner];
    for (Index i = 0; i < std::ssize(peaks); ++i) {
        if (!sizes[i] || sizes[i] >= min_track_faces * 2) continue;
        Index receiver = invalid_id;
        float best_seam = infinity;
        for (Index f = 0; f < std::ssize(faces); ++f) if (owners[f] == i) {
            for (const auto h : track.adjacent[f]) if (h >= 0) {
                const Index g = h / 3, neighbor = owners[g];
                if (neighbor < 0 || neighbor == i || sizes[neighbor] <= sizes[i]) continue;
                const float seam = distance(centers[g], centers[f]) *
                    (2.f - dot(source.faces[faces[f]].normal, source.faces[faces[g]].normal));
                if (seam < best_seam) { best_seam = seam; receiver = neighbor; }
            }
        }
        if (receiver < 0) continue;
        for (auto& owner : owners) if (owner == i) owner = receiver;
        sizes[receiver] += sizes[i];
        sizes[i] = 0;
    }
    std::vector<std::vector<FaceId>> parts(peaks.size());
    for (Index f = 0; f < std::ssize(faces); ++f) {
        if (owners[f] < 0)
            return {};
        parts[owners[f]].push_back(faces[f]);
    }
    std::vector<Candidate> result;
    for (std::size_t i = 0; i < parts.size(); ++i) {
        const auto& part = parts[i];
        if (part.size() < min_track_faces) continue;
        const TrackMesh branch(graph, part);
        const auto apex = track.vertices[peaks[i].vertex];
        Index tip = invalid_id, start = invalid_id;
        float root_cost = infinity;
        for (Index f = 0; f < std::ssize(branch.faces); ++f) {
            const auto parent_face = std::lower_bound(faces.begin(), faces.end(), branch.faces[f]) - faces.begin();
            for (int k = 0; k < 3; ++k) {
                const auto v = track.triangles[parent_face][k];
                if (v == peaks[i].vertex)
                    tip = branch.triangles[f][k];
                const float cost = root_distance[v] + .12f * point_distance[v];
                if (cost < root_cost) {
                    root_cost = cost;
                    start = branch.triangles[f][k];
                }
            }
        }
        if (tip < 0)
            return {};
        std::optional<Candidate> child;
        if (!child && start != tip && root_cost <= std::max(.65f * radius, .40f * root_distance[peaks[i].vertex])) {
            auto connection = attachment_at(source, branch.vertices[start]);
            connection.score = std::max(.25f, connection.score);
            child = measure_track(branch, axial_field(branch, start, tip), true, &connection, false, true);
        }
        if (!child) {
            const auto chart = axial_field(branch, start, tip);
            auto connection = attachment_at(source, branch.vertices[start]);
            connection.score = std::max(connection.score, .25f);
            child = measure_track(branch, chart, true, &connection, true, true);
            if (!child)
                child = measure_track(branch, chart, true, &connection, true, false, true);
            if (!child) {
                const auto projected = projected_field(branch, unit(apex - branch.vertices[start]));
                child = measure_track(branch, projected, true, &connection, true, false, true);
            }
        }
        if (!child) continue;
        // Refuse a basin whose slices doubled back rather than emitting that
        // as a short extra lock. Final bend admission runs after conforming.
        const auto& rings = child->lock.spine_pts;
        bool kinked = false;
        for (std::size_t k = 1; k < rings.size(); ++k)
            kinked |= dot(rings[k - 1].tangent, rings[k].tangent) < .30f;
        if (kinked) continue;
        child->lock.motion_bundle = hanging ? (box.center.y < head.y ? -1 : 1) : 0;
        result.push_back(std::move(*child));
    }
    return result;
}

constexpr unsigned projection_stations = 30;
constexpr float pi = 3.14159265358979323846f;

float max_width(const LockIR& lock) {
    return width(*std::ranges::max_element(lock.spine_pts, {}, width));
}

float canonical_length(const SourceAnalysis& source, const LockIR& lock) {
    return float(lock.spine_pts.back().arc_s /
                 (source.frame.world_units_per_canonical_unit * source.frame.meters_per_world_unit));
}

struct PriorEdges {
    std::vector<float> seam, cut;
};

PriorEdges build_edge_prior(const IncidenceGraph& graph, LockFieldPrior& output,
                            const LockFieldPrior* supplied) {
    const auto& src = graph.source;
    const auto& weld = src.topology.welded_vertex;
    std::map<std::array<VertexId, 2>, std::vector<HalfEdgeId>> edges;
    for (FaceId f = 0; f < std::ssize(src.mesh.triangles); ++f) {
        const auto t = src.mesh.triangles[f];
        for (int k = 0; k < 3; ++k) {
            const auto a = weld[t[(k + 1) % 3]], b = weld[t[(k + 2) % 3]];
            if (a != b) edges[{std::min(a, b), std::max(a, b)}].push_back(3 * f + k);
        }
    }
    PriorEdges slots{std::vector<float>(graph.twin.size()), std::vector<float>(graph.twin.size())};
    if (supplied && supplied->edges.size() != edges.size())
        throw SolveError(MTG_INVALID_ARGUMENT, "Lock prior edge count does not match canonical mesh");
    for (const auto& [key, incident] : edges) {
        LockEdgePrior prior{key, 0.f, 0.f};
        if (supplied) {
            prior = supplied->edges[output.edges.size()];
            if (prior.vertices != key || !(prior.lock_seam_prob >= 0.f && prior.lock_seam_prob <= 1.f &&
                                           prior.cut_edge >= 0.f && prior.cut_edge <= 1.f))
                throw SolveError(MTG_INVALID_ARGUMENT, "Invalid welded edge in lock prior");
        } else if (incident.size() == 2) {
            const auto a = incident[0], b = incident[1];
            const auto axis = unit(src.mesh.vertices[key[1]] - src.mesh.vertices[key[0]]);
            const auto p = src.mesh.vertices[key[0]];
            const auto sa = unit(reject_axis(input_edge(src.mesh, a, 0) - p, axis));
            const auto sb = unit(reject_axis(input_edge(src.mesh, b, 0) - p, axis));
            const auto na = src.faces[a / 3].normal * (graph.reversed[a / 3] ? -1.f : 1.f);
            const auto nb = src.faces[b / 3].normal * (graph.reversed[b / 3] ? -1.f : 1.f);
            // Unlike a sorted-edge signed dihedral, this test is invariant to
            // swapping the two incident faces (including reordered inputs).
            prior.lock_seam_prob = std::clamp(2.f * std::min(dot(na, sb), dot(nb, sa)), 0.f, 1.f);
        }
        output.edges.push_back(prior);
        for (const auto h : incident) {
            slots.seam[h] = prior.lock_seam_prob;
            slots.cut[h] = prior.cut_edge;
        }
    }
    return slots;
}

void refresh_arc(std::span<RibbonLockStation> spine, const SourceAnalysis& src) {
    const auto metres = src.frame.world_units_per_canonical_unit * src.frame.meters_per_world_unit;
    spine.front().arc_s = 0.;
    for (std::size_t i = 1; i < spine.size(); ++i)
        spine[i].arc_s = spine[i - 1].arc_s + metres * distance(spine[i].position, spine[i - 1].position);
    for (auto& s : spine) s.arc_u = s.arc_s / spine.back().arc_s;
}

void reverse_measurement(LockIR& lock, const SourceAnalysis& src) {
    std::ranges::reverse(lock.spine_pts);
    for (auto& s : lock.spine_pts) {
        s.tangent = s.tangent * -1.f;
        s.binormal = s.binormal * -1.f;
        std::swap(s.half_width_left, s.half_width_right);
    }
    refresh_arc(lock.spine_pts, src);
    lock.root_pin = attachment_at(src, lock.spine_pts.front().position).pin;
    lock.has_terminal_apex = false;
}

bool short_exempt(LockRole role) { return role == LockRole::Ahoge || role == LockRole::BraidBead; }

void classify(LockIR& lock, const SourceAnalysis& src, const std::optional<FlatFringe>& fringe,
              const LockFieldPrior* supplied) {
    const float r = src.cranial.skull_radius;
    const auto h = src.cranial.head_center;
    auto& spine = lock.spine_pts;
    if (supplied) {
        double vote = 0., trusted = 0.;
        for (const auto f : lock.owner_faces) {
            const auto& p = supplied->faces[f];
            const auto n = src.faces[f].normal;
            const auto forward = unit(reject_axis(spine[spine.size() / 2].tangent, n));
            const auto weight = src.faces[f].twice_area * p.confidence;
            trusted += weight;
            vote += weight * dot(p.flow, forward);
        }
        if (trusted >= .60 * lock.lock_area && vote < -.25 * trusted) reverse_measurement(lock, src);
    }
    const auto root = spine.front().position - h, tip = spine.back().position - h;
    const auto mid = spine[spine.size() / 2].position - h;
    const float length_r = canonical_length(src, lock) / r, width_r = max_width(lock) / r;
    if (fringe && tip.x > .38f * r && fringe->covers(tip.y + h.y, .07f * r) &&
        std::abs(tip.z + h.z - fringe->z) <= .065f * r && root.z > tip.z + .20f * r) {
        lock.role = LockRole::BluntFringe;
    } else if (tip.z > 1.14f * r && tip.z > root.z + .11f * r && root.z > .51f * r && width_r < .33f) {
        lock.role = LockRole::Ahoge;
    } else if (lock.motion_bundle || (length_r > 1.25f && std::abs(mid.y) > .92f * r &&
               root.y * mid.y > 0.f && std::abs(root.y) > .61f * r && mid.z < root.z - .35f * r)) {
        lock.role = LockRole::Twintail;
        lock.motion_bundle = mid.y < 0.f ? -1 : 1;
    } else if (mid.x < -.47f * r && width_r > .48f && length_r > .80f) {
        lock.role = LockRole::BackBaseCurtain;
    }
    if (supplied) {
        std::array<double, 5> votes{};
        for (const auto f : lock.owner_faces)
            for (std::size_t j = 0; j < votes.size(); ++j)
                votes[j] += src.faces[f].twice_area * supplied->faces[f].confidence * supplied->faces[f].role_probs[j];
        const auto best = std::ranges::max_element(votes);
        const double trusted = std::accumulate(votes.begin(), votes.end(), 0.);
        if (trusted >= .60 * lock.lock_area && *best > .55 * trusted) {
            const auto cls = std::size_t(best - votes.begin());
            if (cls != 1 || lock.role == LockRole::BluntFringe) {
                lock.role = cls == 4 ? (mid.z > .70f * r ? LockRole::Ahoge : LockRole::BraidBead) : LockRole(cls);
                lock.motion_bundle = (mid.y < 0.f ? -1 : 1) *
                    (lock.role == LockRole::BraidBead ? 2 : lock.role == LockRole::Twintail ? 1 : 0);
            }
        }
    }
}

void detect_braid_beads(std::span<LockIR> locks, const SourceAnalysis& src) {
    const auto h = src.cranial.head_center;
    const float r = src.cranial.skull_radius;
    const auto pod = [&](const LockIR& lock) {
        const auto& p = lock.spine_pts[lock.spine_pts.size() / 2];
        const float w = max_width(lock), l = canonical_length(src, lock);
        return (lock.role == LockRole::MainLock || lock.role == LockRole::Twintail) &&
               p.position.z < h.z - .50f * r && l < 1.23f * r && w > .13f * r && w < .60f * r &&
               l < 3.8f * w && depth(p) > .31f * w;
    };
    std::vector<std::size_t> pods;
    for (std::size_t i = 0; i < locks.size(); ++i) if (pod(locks[i])) pods.push_back(i);
    const auto center = [](const auto& lock) { return lock.spine_pts[lock.spine_pts.size() / 2].position; };
    for (const auto i : pods) {
        const auto p = center(locks[i]);
        int higher = 0, lower = 0;
        for (const auto j : pods) {
            if (i == j) continue;
            const auto d = center(locks[j]) - p;
            if (std::hypot(d.x, d.y) > .40f * r || std::abs(d.z) > .94f * r || std::abs(d.z) < .08f * r)
                continue;
            (d.z > 0.f ? higher : lower)++;
        }
        if (higher + lower >= 2) {
            locks[i].role = LockRole::BraidBead;
            locks[i].motion_bundle = p.y < h.y ? -2 : 2;
        }
    }
}

RibbonLockStation interpolate_raw(std::span<const RibbonLockStation> raw, float u) {
    const auto b = std::clamp(std::ranges::lower_bound(raw, double(u), {}, &RibbonLockStation::arc_u),
                              raw.begin() + 1, raw.end() - 1);
    const auto a = b - 1;
    const float t = float((u - a->arc_u) / (b->arc_u - a->arc_u));
    auto out = t < .5f ? *a : *b;
    out.position = lerp(a->position, b->position, t);
    out.normal = unit(lerp(a->normal, b->normal, t));
    out.half_width_left = std::lerp(a->half_width_left, b->half_width_left, t);
    out.half_width_right = std::lerp(a->half_width_right, b->half_width_right, t);
    out.has_outer_rails = a->has_outer_rails && b->has_outer_rails;
    if (out.has_outer_rails)
        for (std::size_t k = 0; k < out.outer_rails.size(); ++k)
            out.outer_rails[k] = lerp(a->outer_rails[k], b->outer_rails[k], t);
    out.raw_section_width = std::lerp(a->raw_section_width, b->raw_section_width, t);
    return out;
}

// An underlaid band is generated rather than measured. Only that band
// needs an authored envelope; outer lock widths come from source contours.
float undercoat_envelope(float u) {
    if (u <= .39f) return 1.f - std::pow(1.f - u / .39f, 3.f);
    if (u <= .83f) return 1.f - .20f * std::pow((u - .39f) / .44f, 2.f);
    return .80f * (1.f - std::pow((u - .83f) / .17f, 2.35f));
}

// On the union of the spline knots and the raw polyline knots the
// residual is cubic. Its Bezier convex hull provides a bound everywhere,
// not just at the chosen output rings. Subdivide only near the threshold.
float curve_error_bound(const RibbonSpline& curve, std::span<const RibbonLockStation> raw, float bound) {
    const float last = float(curve.knots.size() - 1);
    float error = 0.f;
    std::size_t m = 1;
    for (std::size_t i = 1; i < raw.size() && m < curve.knots.size();) {
        const float lo = std::max(float(raw[i - 1].arc_u * last), float(m - 1));
        const float hi = std::min(float(raw[i].arc_u * last), float(m));
        if (lo < hi) {
            const auto& a = raw[i - 1];
            const auto& b = raw[i];
            const float begin = float(a.arc_u * last), end = float(b.arc_u * last);
            const auto slope = (b.position - a.position) * (1.f / (end - begin));
            const auto c0 = curve.evaluate(lo), c1 = curve.evaluate(hi);
            const auto p0 = c0[0] - (a.position + slope * (lo - begin));
            const auto p1 = c1[0] - (a.position + slope * (hi - begin));
            const float step = (hi - lo) / 3.f;
            const auto clip = [&](const auto& self, Vec3f x0, Vec3f x1, Vec3f x2, Vec3f x3, int depth) -> float {
                const float upper = std::max({length(x0), length(x1), length(x2), length(x3)});
                if (depth == 0 || upper <= bound || std::max(length(x0), length(x3)) > bound) return upper;
                const auto p = (x0 + x1) * .5f, q = (x1 + x2) * .5f, r = (x2 + x3) * .5f;
                const auto l = (p + q) * .5f, h = (q + r) * .5f, mid = (l + h) * .5f;
                return std::max(self(self, x0, p, l, mid, depth - 1), self(self, mid, h, r, x3, depth - 1));
            };
            error = std::max(error, clip(clip, p0, p0 + (c0[1] - slope) * step,
                                        p1 - (c1[1] - slope) * step, p1, 7));
        }
        if (float(raw[i].arc_u * last) <= float(m)) ++i;
        else ++m;
    }
    return error;
}

float ring_turn(Vec3f a, Vec3f b) { return std::acos(std::clamp(dot(a, b), -1.f, 1.f)) * (180.f / pi); }

void project_lock(LockIR& lock, const SourceAnalysis& src, const std::optional<FlatFringe>& fringe) {
    const float r = src.cranial.skull_radius;
    lock.measured_width = max_width(lock);
    const bool blunt = lock.role == LockRole::BluntFringe && !lock.recessed_base;
    lock.terminal = blunt ? RibbonTerminal::blunt : RibbonTerminal::pointed;
    auto raw = std::exchange(lock.spine_pts, {});
    std::vector<Vec3f> controls(projection_stations);
    for (unsigned i = 0; i < controls.size(); ++i)
        controls[i] = interpolate_raw(raw, float(i) / float(controls.size() - 1)).position;
    const auto measured = controls;
    if (lock.role == LockRole::BluntFringe && !lock.recessed_base && fringe)
        controls.back().z = fringe->z;
    const float allowed_error = (lock.recessed_base ? .15f : .035f) * r;
    constexpr float turn_limit = 14.f;
    std::optional<RibbonSpline> best;
    std::array<float, projection_stations> best_times{};
    float best_turn = infinity, best_error = infinity, best_quality = infinity;
    for (unsigned pass = 0; pass < 72; ++pass) {
        const RibbonSpline curve(controls);
        Vec3f last = controls.front(), old_dir{};
        float maxturn = 0.f, error = 0.f;
        constexpr unsigned samples_per_knot = 12;
        constexpr unsigned dense = samples_per_knot * (projection_stations - 1);
        std::array<float, projection_stations> times{};
        std::iota(times.begin(), times.end(), 0.f);
        for (unsigned j = 1; j <= dense; ++j) {
            const float t = float(j) / samples_per_knot;
            const auto p = curve.evaluate(t)[0];
            const auto q = interpolate_raw(raw, t / (projection_stations - 1)).position;
            error = std::max(error, distance(p, q));
            if (j % samples_per_knot == 0) {
                const auto dir = unit(p - last);
                if (j > samples_per_knot) maxturn = std::max(maxturn, ring_turn(dir, old_dir));
                old_dir = dir;
                last = p;
            }
        }
        if (error <= allowed_error * 1.001f)
            error = curve_error_bound(curve, raw, allowed_error);
        if (maxturn > turn_limit) {
            // Slices are measured in arc space; emitted rings also need
            // resolution where the same C2 curve turns rapidly.
            std::array<float, dense + 1> bend{};
            auto previous = unit(curve.evaluate(0.f)[1]);
            for (unsigned j = 1; j <= dense; ++j) {
                const auto next = unit(curve.evaluate(float(j) / samples_per_knot)[1]);
                bend[j] = bend[j - 1] + ring_turn(previous, next);
                previous = next;
            }
            for (const float mix : {.24f, .45f, .64f, .79f, .91f}) {
                if (bend.back() <= 1e-5f) break;
                std::array<float, dense + 1> cumulative{};
                for (unsigned j = 0; j <= dense; ++j)
                    cumulative[j] = std::lerp(float(j) / dense, bend[j] / bend.back(), mix);
                auto trial = times;
                for (unsigned k = 1; k + 1 < trial.size(); ++k) {
                    const float f = float(k) / float(trial.size() - 1);
                    const auto pos = std::lower_bound(cumulative.begin() + 1, cumulative.end(), f);
                    trial[k] = (float(pos - cumulative.begin() - 1) + (f - *(pos - 1)) / (*pos - *(pos - 1))) / samples_per_knot;
                }
                float turn = 0.f;
                Vec3f a = curve.evaluate(0.f)[0], t{};
                for (unsigned k = 1; k < trial.size(); ++k) {
                    const auto b = curve.evaluate(trial[k])[0];
                    const auto chord = unit(b - a);
                    if (k > 1) turn = std::max(turn, ring_turn(t, chord));
                    t = chord; a = b;
                }
                if (turn < maxturn) { maxturn = turn; times = trial; }
            }
        }
        const bool feasible = error <= allowed_error * 1.001f;
        const bool best_feasible = best_error <= allowed_error * 1.001f;
        float variation = 0.f;
        Vec3f previous{};
        for (std::size_t i = 1; i < times.size(); ++i) {
            const auto tangent = unit(curve.evaluate(times[i])[0] - curve.evaluate(times[i - 1])[0]);
            if (i > 1) variation += ring_turn(previous, tangent);
            previous = tangent;
        }
        const float quality = .26f * variation + .65f * maxturn + 1.9f * std::max(0.f, maxturn - 16.f);
        if (!best || (feasible && (!best_feasible || quality < best_quality)) || (!feasible && !best_feasible && error < best_error)) {
            best = curve;
            best_times = times;
            best_error = error;
            best_quality = quality;
            best_turn = maxturn;
        }
        if (pass >= 20 && feasible && maxturn <= turn_limit) break;
        // Search a wider fairness stencil when nearest-neighbor relaxation
        // is trapped by a very short curvature spike. All candidates are
        // still tested against the original, unmodified measurement.
        if (pass == 31 && !lock.recessed_base && best_turn > 15.f) {
            for (std::size_t i = 1; i + 1 < controls.size(); ++i) {
                const auto a = i > 3 ? i - 3 : 0, b = std::min(i + 3, controls.size() - 1);
                const auto chord = lerp(measured[a], measured[b], float(i - a) / float(b - a));
                const auto offset = chord - measured[i];
                controls[i] = measured[i] + offset * std::min(.8f, .78f * allowed_error / std::max(1e-12f, length(offset)));
            }
            continue;
        }
        const auto prior = controls;
        for (std::size_t i = 1; i + 1 < controls.size(); ++i) {
            const auto offset = (prior[i - 1] + prior[i + 1] - prior[i] * 2.f) * .32f + prior[i] - measured[i];
            controls[i] = measured[i] + offset * std::min(1.f, .92f * allowed_error / std::max(1e-12f, length(offset)));
        }
    }
    lock.spine_error = best_error;
    lock.max_turn_degrees = best_turn;
    auto& spine = lock.spine_pts;
    // An adaptive spine can otherwise leave one long, straight chord across
    // the entire final taper. Add two C2 samples if the shoulder is sparse;
    // these are envelope support, not a second width fit.
    std::vector<float> times(best_times.begin(), best_times.end());
    std::array<float, projection_stations> length_at{};
    for (std::size_t i = 1; i < best_times.size(); ++i)
        length_at[i] = length_at[i - 1] + distance(best->evaluate(best_times[i - 1])[0], best->evaluate(best_times[i])[0]);
    for (const float u : {.86f, .93f}) {
        const float arc = u * length_at.back();
        const auto i = std::size_t(std::lower_bound(length_at.begin() + 1, length_at.end(), arc) - length_at.begin());
        if (std::min(arc - length_at[i - 1], length_at[i] - arc) < .012f * length_at.back()) continue;
        times.push_back(std::lerp(best_times[i - 1], best_times[i], (arc - length_at[i - 1]) / (length_at[i] - length_at[i - 1])));
    }
    std::ranges::sort(times);
    // A concentrated but finite bend may need more candidate knots than
    // fit in the master profile. Subdivide just those spans; Stage 4 still
    // selects its rings under the actual triangle budget.
    if (best_turn > 16.f) {
        for (int pass = 0; pass < 3 && times.size() < 46; ++pass) {
            std::vector<std::pair<float, std::size_t>> bends;
            for (std::size_t j = 1; j + 1 < times.size(); ++j) {
                const auto p = best->evaluate(times[j])[0];
                const auto a = p - best->evaluate(times[j - 1])[0];
                const auto b = best->evaluate(times[j + 1])[0] - p;
                const auto angle = ring_turn(unit(a), unit(b));
                if (angle > 15.f) bends.emplace_back(angle, j);
            }
            if (bends.empty()) break;
            std::ranges::sort(bends, std::greater{});
            std::vector<float> extra;
            for (const auto& [angle, j] : bends) {
                if (times.size() + extra.size() + 2 > 46) break;
                extra.push_back(std::midpoint(times[j - 1], times[j]));
                extra.push_back(std::midpoint(times[j], times[j + 1]));
            }
            times.insert(times.end(), extra.begin(), extra.end());
            std::ranges::sort(times);
            times.erase(std::unique(times.begin(), times.end()), times.end());
        }
    }
    spine.resize(times.size());
    for (unsigned i = 0; i < spine.size(); ++i) {
        const float t = times[i], u = t / (projection_stations - 1);
        auto& q = spine[i];
        q = interpolate_raw(raw, u);
        const auto fitted = best->evaluate(t);
        q.position = fitted[0];
        q.tangent = unit(fitted[1]);
        auto target = unit(reject_axis(q.normal, q.tangent));
        if (!i) {
            if (length(target) < .5f) target = unit(reject_axis(q.position - src.cranial.head_center, q.tangent));
            if (length(target) < .5f) target = unit(cross(q.tangent, std::abs(q.tangent.z) < .8f ? Vec3f{0,0,1} : Vec3f{1,0,0}));
            q.normal = target;
            q.roll = 0.f;
        } else {
            const auto& prev = spine[i - 1];
            const auto carried = transport(prev.normal, prev.tangent, q.tangent);
            if (length(target) < .5f) target = carried;
            if (dot(target, carried) < 0.f) target = target * -1.f;
            const float roll = std::clamp(std::atan2(dot(cross(carried, target), q.tangent), dot(carried, target)),
                                          -pi / 18.f, pi / 18.f);
            q.normal = carried * std::cos(roll) + cross(q.tangent, carried) * std::sin(roll);
            q.roll = prev.roll + roll;
        }
        q.binormal = unit(cross(q.tangent, q.normal));
        q.normal = cross(q.binormal, q.tangent);
    }
    refresh_arc(spine, src);
    lock.max_turn_degrees = 0.f;
    for (std::size_t i = 1; i + 1 < spine.size(); ++i)
        lock.max_turn_degrees = std::max(lock.max_turn_degrees,
            ring_turn(unit(spine[i].position - spine[i - 1].position), unit(spine[i + 1].position - spine[i].position)));
    for (auto& q : spine) {
        const float u = float(q.arc_u);
        const float w = lock.recessed_base ? lock.measured_width * undercoat_envelope(u) : width(q);
        const float left = lock.recessed_base ? .5f : q.half_width_left / std::max(width(q), 1e-12f);
        q.half_width_left = w * left;
        q.half_width_right = w * (1.f - left);
        q.thickness_out = lock.recessed_base ? .014f * w : .045f * w;
        q.thickness_in = .17f * w - q.thickness_out;
    }
}

// Closest point on a non-degenerate triangle, or on its boundary. Using
// only the lock's sorted owner face list is essential near overlapping locks.
Vec3f owned_surface_point(const SourceAnalysis& src, std::span<const FaceId> faces, Vec3f p) {
    float best = infinity;
    Vec3f result = p;
    for (const auto f : faces) {
        const auto tri = src.mesh.triangles[f];
        const auto a = src.mesh.vertices[tri[0]], b = src.mesh.vertices[tri[1]], c = src.mesh.vertices[tri[2]];
        const auto ab = b - a, ac = c - a, n = cross(ab, ac);
        const auto v = p - a;
        const float nn = dot(n, n), h = dot(n, v);
        if (nn > 0.f) {
            if (h * h > best * nn) continue;
            const float y = dot(cross(v, ac), n), z = dot(cross(ab, v), n);
            if (y >= 0.f && z >= 0.f && y + z <= nn) {
                result = p - n * (h / nn);
                best = h * h / nn;
                continue;
            }
        }
        for (const auto& [x, y] : {std::pair{a, b}, std::pair{b, c}, std::pair{c, a}}) {
            const auto e = y - x;
            const float e2 = dot(e, e);
            const auto q = e2 > 0.f ? x + e * std::clamp(dot(p - x, e) / e2, 0.f, 1.f) : x;
            const auto d = p - q;
            if (const float d2 = dot(d, d); d2 < best) { best = d2; result = q; }
        }
    }
    return result;
}

void conform_outer_rails(LockIR& lock, const SourceAnalysis& src, const std::optional<FlatFringe>& fringe) {
    auto& spine = lock.spine_pts;
    const float r = src.cranial.skull_radius;
    const bool flat = lock.role == LockRole::BluntFringe && fringe.has_value();
    const bool pointed = lock.terminal == RibbonTerminal::pointed;
    std::vector<float> observed, envelope;
    observed.reserve(spine.size());
    const auto rails = [&](std::size_t i, std::size_t k) { return spine[i].outer_rails[k]; };
    auto smoothed = std::vector<std::array<Vec3f, 3>>(spine.size());
    for (std::size_t i = 0; i < spine.size(); ++i) {
        if (!spine[i].has_outer_rails)
            throw SolveError(MTG_INTERNAL_ERROR, "Recognized lock lost its measured section rails");
        for (std::size_t k = 0; k < 3; ++k) {
            const auto p = rails(i, k);
            auto q = p;
            if (i && i + 1 < spine.size()) {
                const float f = float((spine[i].arc_u - spine[i - 1].arc_u) / (spine[i + 1].arc_u - spine[i - 1].arc_u));
                const auto offset = lerp(rails(i - 1, k), rails(i + 1, k), f) - p;
                q = p + offset * std::min(.20f, .007f * r / std::max(1e-12f, length(offset)));
            }
            smoothed[i][k] = owned_surface_point(src, lock.owner_faces, q);
        }
    }
    for (std::size_t i = 0; i < spine.size(); ++i) {
        auto& q = spine[i];
        observed.push_back(std::min(q.raw_section_width, distance(smoothed[i][0], smoothed[i][2])));
        q.outer_rails = smoothed[i];
    }
    envelope = observed;
    const float aspect_limit = canonical_length(src, lock) / (canonical_length(src, lock) < .85f * r ? 2.401f : 2.001f);
    const bool limit_aspect = !short_exempt(lock.role) && !flat;
    for (std::size_t i = 0; i < envelope.size(); ++i) {
        float cap = observed[i];
        if (limit_aspect) cap = std::min(cap, aspect_limit);
        if (i && i + 1 < envelope.size()) {
            const auto& a = spine[i - 1]; const auto& b = spine[i + 1];
            const auto f = float((spine[i].arc_u - a.arc_u) / (b.arc_u - a.arc_u));
            cap = std::min(cap, std::lerp(observed[i], std::lerp(observed[i - 1], observed[i + 1], f), .24f));
        }
        cap *= std::min(1.f, float(spine[i].arc_u) / .115f);
        envelope[i] = cap;
    }
    if (pointed) envelope.back() = 0.f;
    // For each peak, the outward running minimum is the greatest admissible
    // unimodal minorant under the measured widths. Select the peak with
    // least arc-weighted area loss, without ever inflating a source waist.
    auto best = envelope;
    float area = -1.f;
    for (std::size_t m = 1; m < envelope.size(); ++m) {
        auto trial = envelope;
        for (std::size_t i = m; i + 1 < trial.size(); ++i) trial[i + 1] = std::min(trial[i], trial[i + 1]);
        for (std::size_t i = m; i > 0; --i) trial[i - 1] = std::min(trial[i], trial[i - 1]);
        float score = 0.f;
        for (std::size_t i = 1; i < trial.size(); ++i)
            score += (trial[i - 1] + trial[i]) * float(spine[i].arc_u - spine[i - 1].arc_u);
        if (score > area) { area = score; best = std::move(trial); }
    }
    envelope = std::move(best);
    lock.measured_width = 0.f;
    for (std::size_t i = 0; i < spine.size(); ++i) {
        auto& q = spine[i];
        auto& [left, crest, right] = q.outer_rails;
        const auto across = right - left;
        const float chord = length(across);
        const float wanted = std::max(.00008f * r, std::min(chord, envelope[i]));
        if (chord > 1e-8f && i) {
            const float f = std::min(1.f, wanted / chord);
            const auto pivot = left + across * std::clamp(dot(crest - left, across) / (chord * chord), .12f, .88f);
            left = lerp(pivot, left, f); right = lerp(pivot, right, f);
        }
        if (i + 1 == spine.size() && flat) {
            // The contour was measured just above the common horizontal
            // rim. Remove only the shared height residual, not either XY rail.
            left.z = crest.z = right.z = fringe->z;
        }
        if (!i || (pointed && i + 1 == spine.size())) left = right = crest;
        const float w = distance(left, right);
        const auto axis = unit(right - left);
        q.half_width_left = std::clamp(dot(crest - left, axis), 0.f, w);
        q.half_width_right = w - q.half_width_left;
        q.thickness_out = 0.f;
        q.thickness_in = .17f * w;
        lock.measured_width = std::max(lock.measured_width, w);
    }
}

LockFacePrior observe_face(const SourceAnalysis& src, FaceId f, const LockIR& lock, float confidence) {
    const auto tri = src.mesh.triangles[f];
    const auto p = (src.mesh.vertices[tri[0]] + src.mesh.vertices[tri[1]] + src.mesh.vertices[tri[2]]) * (1.f / 3.f);
    const auto& spine = lock.spine_pts;
    LockFacePrior prior;
    float best = infinity;
    for (std::size_t i = 1; i < spine.size(); ++i) {
        const auto& a = spine[i - 1];
        const auto& b = spine[i];
        const auto chord = b.position - a.position;
        const float t = std::clamp(dot(p - a.position, chord) / std::max(dot(chord, chord), 1e-15f), 0.f, 1.f);
        const auto offset = p - lerp(a.position, b.position, t);
        const float d2 = dot(offset, offset);
        if (d2 >= best) continue;
        best = d2;
        prior.flow = unit(reject_axis(chord, src.faces[f].normal));
        prior.confidence = length(prior.flow) > .5f ? confidence : 0.f;
        prior.v_progress = float(std::lerp(a.arc_u, b.arc_u, t));
        const float side = dot(offset, unit(lerp(a.binormal, b.binormal, t)));
        const float w = side < 0.f ? std::lerp(a.half_width_left, b.half_width_left, t) :
                                    std::lerp(a.half_width_right, b.half_width_right, t);
        prior.abs_u = std::min(1.f, std::abs(side) / std::max(w, 1e-8f));
    }
    prior.role_probs.fill(0.f);
    prior.role_probs[std::min<std::size_t>(4, std::size_t(lock.role))] = 1.f;
    return prior;
}

void measure_fringe_hem(const IncidenceGraph& graph, LockIR& lock, const FlatFringe& fringe) {
    const float r = graph.source.cranial.skull_radius;
    auto& spine = lock.spine_pts;
    if (std::abs(spine.back().position.z - fringe.z) < 1e-5f * r) return;
    const TrackMesh track(graph, lock.owner_faces);
    std::vector<float> height;
    height.reserve(track.vertices.size());
    for (const auto p : track.vertices) height.push_back(p.z);
    // Observe a contour just above the brow line: clipping at the very
    // bottom can collapse to coplanar source edges, not a valid contour.
    const auto sections = contours_at(track, height, fringe.z + .006f * r);
    const auto section = std::ranges::min_element(sections, {}, [&](const Contour& c) {
        return distance(c.center, spine.back().position);
    });
    if (section == sections.end() || distance(section->center, spine.back().position) > .095f * r) return;
    auto& tip = spine.back();
    const auto previous = spine[spine.size() - 2].position;
    const auto end = Vec3f{section->center.x, section->center.y, fringe.z};
    const auto step = distance(previous, end);
    if (step <= 1e-6f * r || dot(end - previous, tip.tangent) < .45f * step) return;
    tip.position = end;
    tip.half_width_left = tip.half_width_right = 0.f;
    measure_section(track, *section, tip);
    refresh_arc(spine, graph.source);
}

std::optional<LockIR> remeasure_lock(const IncidenceGraph& graph, const LockIR& original, bool axis_chart) {
    const TrackMesh track(graph, original.owner_faces);
    const auto& spine = original.spine_pts;
    const auto closest = [&](Vec3f p) {
        return Index(std::ranges::min_element(track.vertices, {}, [&](Vec3f q) { return distance(p, q); }) - track.vertices.begin());
    };
    const auto root = closest(spine.front().position), tip = closest(spine.back().position);
    if (root == tip) return std::nullopt;
    auto field = axis_chart ? projected_field(track, unit(spine.back().position - spine.front().position)) :
                             axial_field(track, root, tip);
    auto attach = attachment_at(graph.source, spine.front().position);
    attach.score = std::max(.16f, attach.score);
    if (auto candidate = measure_track(track, std::move(field), true, &attach, true, false, true)) {
        auto& lock = candidate->lock;
        const float r = graph.source.cranial.skull_radius;
        // The chart may improve slice coherence but may not switch ends or
        // abandon a major swath of the original route on a coarse projection.
        if (distance(lock.spine_pts.front().position, spine.front().position) > .20f * r ||
            distance(lock.spine_pts.back().position, spine.back().position) > .20f * r ||
            canonical_length(graph.source, lock) < std::max(short_exempt(original.role) ? 0.f : .55f * r,
                .77f * canonical_length(graph.source, original)))
            return std::nullopt;
        lock.motion_bundle = original.motion_bundle;
        lock.role = original.role;
        return std::move(lock);
    }
    return std::nullopt;
}

// Work on the measured route, not on the discretized output. A hairpin
// near an endpoint is a contour hook; an interior hairpin is a branch break.
std::size_t hairpin(std::span<const RibbonLockStation> s, float window_u) {
    std::size_t cut = 0;
    float worst = 85.f;
    for (std::size_t i = 1; i + 1 < s.size(); ++i) {
        const auto p = s[i].position;
        const float local = ring_turn(unit(p - s[i - 1].position), unit(s[i + 1].position - p));
        const float u = float(s[i].arc_u);
        const auto left = interpolate_raw(s, std::max(0.f, u - window_u)).position;
        const auto right = interpolate_raw(s, std::min(1.f, u + window_u)).position;
        // A reversal can be split over several fine input slices. Use a
        // short physical window as well, with a larger angle threshold so
        // ordinary smooth curls do not become branch boundaries.
        const float across = ring_turn(unit(p - left), unit(right - p));
        const float severity = std::max(local, across - 14.f);
        if (severity > worst) { worst = severity; cut = i; }
    }
    return cut;
}

float route_distance_squared(Vec3f p, std::span<const RibbonLockStation> s) {
    float result = infinity;
    for (std::size_t i = 1; i < s.size(); ++i) {
        const auto d = s[i].position - s[i - 1].position;
        const auto q = p - s[i - 1].position;
        const float t = std::clamp(dot(q, d) / std::max(1e-18f, dot(d, d)), 0.f, 1.f);
        const auto e = q - d * t;
        result = std::min(result, dot(e, e));
    }
    return result;
}

Vec3f lock_face_center(const SourceAnalysis& src, FaceId f) {
    const auto tri = src.mesh.triangles[f];
    return (src.mesh.vertices[tri[0]] + src.mesh.vertices[tri[1]] + src.mesh.vertices[tri[2]]) * (1.f / 3.f);
}

bool slender(const LockIR& lock, const SourceAnalysis& src) {
    if (short_exempt(lock.role) || lock.role == LockRole::BluntFringe) return true;
    const float len = canonical_length(src, lock);
    return len >= (len < .85f * src.cranial.skull_radius ? 2.4f : 2.f) * max_width(lock);
}

// Resolve a too-wide fragment into a nearby continuation, preferring a
// repaired mesh boundary over simple spatial proximity. A disconnected
// fragment can join only an overlapping bank with the same local flow.
bool merge_fragment(std::span<LockIR> locks, std::size_t i, const IncidenceGraph& graph,
                    std::span<std::int32_t> owner, bool require_subsumption) {
    auto& a = locks[i];
    const auto& src = graph.source;
    const float r = src.cranial.skull_radius;
    std::map<std::size_t, unsigned> border;
    for (const auto f : a.owner_faces) for (int e = 0; e < 3; ++e) {
        const auto t = graph.twin[std::size_t(f) * 3 + e];
        if (t == invalid_id) continue;
        const auto j = owner[t / 3];
        if (j >= 0 && std::size_t(j) != i) ++border[std::size_t(j)];
    }
    std::size_t best = locks.size();
    float score = infinity;
    for (std::size_t j = 0; j < locks.size(); ++j) {
        auto& b = locks[j];
        if (j == i || b.owner_faces.empty() || short_exempt(b.role) || !slender(b, src) ||
            canonical_length(src, b) < (require_subsumption ? .82f : .95f) * canonical_length(src, a) ||
            (require_subsumption && (b.lock_area < a.lock_area || max_width(a) > 1.18f * max_width(b)))) continue;
        const auto shared = border.contains(j) ? border.at(j) : 0u;
        float worst = 0.f, mean = 0.f;
        for (float u : {0.f, .25f, .50f, .75f, 1.f}) {
            const auto p = interpolate_raw(a.spine_pts, u);
            float error = infinity;
            for (std::size_t k = 1; k < b.spine_pts.size(); ++k) {
                const auto& x = b.spine_pts[k - 1];
                const auto& y = b.spine_pts[k];
                const auto chord = y.position - x.position;
                const float t = std::clamp(dot(p.position - x.position, chord) / std::max(dot(chord, chord), 1e-18f), 0.f, 1.f);
                if (dot(unit(chord), p.tangent) < .35f && (require_subsumption || !shared)) continue;
                if (dot(p.normal, unit(lerp(x.normal, y.normal, t))) < .15f) continue;
                const float separation = distance(p.position, lerp(x.position, y.position, t));
                const float corridor = require_subsumption ? .60f * std::lerp(width(x), width(y), t) + .075f * r : 0.f;
                error = std::min(error, std::max(0.f, separation - corridor));
            }
            worst = std::max(worst, error);
            mean += .2f * error;
        }
        const float limit = (require_subsumption ? (shared ? .19f : .125f) : shared ? .70f : .50f) * r;
        const float rank = mean + .26f * worst - (shared ? .045f * r : 0.f);
        if (worst <= limit && rank < score) { score = rank; best = j; }
    }
    if (best == locks.size()) return false;
    auto& b = locks[best];
    const auto n = b.owner_faces.size();
    b.owner_faces.insert(b.owner_faces.end(), a.owner_faces.begin(), a.owner_faces.end());
    std::inplace_merge(b.owner_faces.begin(), b.owner_faces.begin() + n, b.owner_faces.end());
    b.lock_area += a.lock_area;
    for (const auto f : a.owner_faces) owner[f] = std::int32_t(best);
    a.owner_faces.clear();
    return true;
}

bool split_hairpin(const SourceAnalysis& src, LockIR& lock, std::size_t k, LockIR& other) {
    auto& spine = lock.spine_pts;
    const float len = canonical_length(src, lock), r = src.cranial.skull_radius;
    if (spine[k].arc_u * len < .55f * r || (1. - spine[k].arc_u) * len < .55f * r) return false;
    const auto left = std::span(spine).first(k + 1), right = std::span(spine).subspan(k);
    std::vector<FaceId> faces[2];
    double area[2]{};
    for (const auto f : lock.owner_faces) {
        const auto p = lock_face_center(src, f);
        const int bank = route_distance_squared(p, left) > route_distance_squared(p, right);
        faces[bank].push_back(f);
        area[bank] += .5 * src.faces[f].twice_area;
    }
    if (std::min(faces[0].size(), faces[1].size()) < min_track_faces || std::min(area[0], area[1]) < .023 * r * r)
        return false;
    other = lock;
    other.spine_pts.assign(right.begin(), right.end());
    spine.resize(k + 1);
    lock.has_terminal_apex = false;
    if (lock.role == LockRole::BluntFringe) lock.role = LockRole::MainLock;
    for (int bank = 0; bank < 2; ++bank) {
        auto& l = bank ? other : lock;
        auto& s = l.spine_pts;
        l.owner_faces = std::move(faces[bank]);
        l.lock_area = area[bank];
        // Each new branch gets a source witness on its own bank; the
        // station at the cut may have inherited the other bank's face.
        if (!std::binary_search(l.owner_faces.begin(), l.owner_faces.end(), s.front().surface.face)) {
            const auto f = std::ranges::min_element(l.owner_faces, {}, [&](FaceId id) {
                return distance(s.front().position, lock_face_center(src, id));
            });
            s.front().surface = {*f, {1.f / 3.f, 1.f / 3.f, 1.f / 3.f}};
        }
        s.front().tangent = unit(s[1].position - s.front().position);
        s.back().tangent = unit(s.back().position - s[s.size() - 2].position);
        refresh_arc(s, src);
        if (bank) l.root_pin = attachment_at(src, s.front().position).pin;
    }
    return true;
}

// The rescue works only in the visible frontal band. A geometric envelope
// of the already-projected Layer 1 diamonds prevents treating an ownership
// gap under an existing card as a second visible fringe.
struct FrontTriangle {
    Vec3f a, b, c;
    float ymin, ymax, zmin, zmax;
};

std::vector<LockIR> rescue_frontal_locks(const IncidenceGraph& graph, const RibbonLockParseResult& result,
                                        const std::optional<FlatFringe>& fringe) {
    if (fringe) return {}; // The planar source hem already has its own recognition and projection.
    const auto& src = graph.source;
    const auto head = src.cranial.head_center;
    const float r = src.cranial.skull_radius;
    std::vector<FrontTriangle> occluders;
    const auto add = [&](Vec3f a, Vec3f b, Vec3f c) {
        if (std::max({a.x, b.x, c.x}) < head.x + .28f * r || std::max({a.z,b.z,c.z}) < head.z - .52f * r) return;
        occluders.push_back({a,b,c,std::min({a.y,b.y,c.y}),std::max({a.y,b.y,c.y}),
            std::min({a.z,b.z,c.z}),std::max({a.z,b.z,c.z})});
    };
    const auto section = [](const RibbonLockStation& s) {
        return std::array{s.position - s.binormal * s.half_width_left, s.position + s.normal * s.thickness_out,
                          s.position + s.binormal * s.half_width_right, s.position - s.normal * s.thickness_in};
    };
    for (const auto& l : result.locks) {
        const auto& s = l.spine_pts;
        for (std::size_t i = 1; i < s.size(); ++i) {
            const auto a = section(s[i - 1]), b = section(s[i]);
            for (int j = 0; j < 4; ++j) {
                const int k = (j + 1) % 4;
                add(a[j], a[k], b[k]);
                add(a[j], b[k], b[j]);
            }
        }
    }
    const auto covered = [&](Vec3f p) {
        for (const auto& t : occluders) {
            if (p.y < t.ymin || p.y > t.ymax || p.z < t.zmin || p.z > t.zmax) continue;
            const auto d = t.b - t.a, e = t.c - t.a, q = p - t.a;
            const float det = d.y * e.z - d.z * e.y;
            if (std::abs(det) <= 1e-9f * r * r) continue;
            const float u = (q.y * e.z - q.z * e.y) / det, v = (d.y * q.z - d.z * q.y) / det;
            if (u >= 0.f && v >= 0.f && u + v <= 1.f && t.a.x + u * d.x + v * e.x > p.x - .11f * r) return true;
        }
        return false;
    };
    const auto azimuth = [&](Vec3f p) { return std::atan2(p.y - head.y, p.x - head.x); };
    constexpr float limit = 55.f * pi / 180.f;
    std::vector<std::uint8_t> state(src.faces.size());
    std::vector<float> angle(src.faces.size()), exposure(src.faces.size());
    const Vec3f front{1.f,0.f,0.f};
    const float front_plane = src.exterior_bvh.root_bounds.max.x + r;
    for (const auto f : graph.eligible) {
        if (result.face_owner[f] >= 0 || src.faces[f].classification != FaceClass::exterior) continue;
        const auto p = lock_face_center(src, f);
        const auto q = p - head;
        if (q.x < .32f * r || q.z < -.47f * r || q.z > 1.50f * r) continue;
        angle[f] = azimuth(p);
        if (std::abs(angle[f]) > limit) continue;
        const auto hit = ray_cast(src.mesh, src.exterior_bvh, {front_plane, p.y, p.z}, front * -1.f, front_plane - p.x + .004f * r);
        if (!hit || hit->position.x > p.x + .10f * r) continue;
        state[f] = 1;
        if (!covered(p) && hit->position.x <= p.x + .045f * r)
            exposure[f] = .5f * src.faces[f].twice_area * std::abs(src.faces[f].normal.x);
    }
    std::vector<std::vector<FaceId>> patches;
    for (const auto seed : graph.eligible) {
        if (state[seed] != 1) continue;
        std::vector<FaceId> faces{seed};
        state[seed] = 2;
        float area = 0.f;
        for (std::size_t i = 0; i < faces.size(); ++i) {
            const auto f = faces[i];
            area += exposure[f];
            for (const auto h : std::span(graph.twin).subspan(3 * f, 3)) {
                if (h < 0 || state[h / 3] != 1) continue;
                state[h / 3] = 2;
                faces.push_back(h / 3);
            }
        }
        if (faces.size() >= min_track_faces && area >= .030f * r * r) patches.push_back(std::move(faces));
    }
    struct Rescue { LockIR lock; float visible_area; };
    std::vector<Rescue> candidates;
    for (const auto& patch : patches) {
        const auto [a, b] = std::ranges::minmax_element(patch, {}, [&](FaceId f) { return angle[f]; });
        const float lo = angle[*a], hi = angle[*b];
        float radial = 0.f;
        for (const auto f : patch) {
            const auto d = lock_face_center(src, f) - head;
            radial += std::hypot(d.x, d.y);
        }
        radial /= float(patch.size());
        const int columns = std::clamp(int(std::lround((hi - lo) * radial / (.18f * r))), 1, 15);
        std::vector<std::pair<float, float>> creases;
        for (const auto& valley : graph.valleys) {
            const float a = angle[valley.a.slot / 3], b = angle[valley.b.slot / 3];
            if (a < lo || a > hi || b < lo || b > hi) continue;
            if (std::ranges::find(patch, valley.a.slot / 3) == patch.end() ||
                std::ranges::find(patch, valley.b.slot / 3) == patch.end()) continue;
            creases.emplace_back(.5f * (a + b), valley.length);
        }
        // Prefer a measured longitudinal valley or the saddle between tip
        // peaks. A shell with weak crease evidence retains regular columns.
        std::vector<float> boundaries{lo};
        for (int j = 1; j < columns; ++j) {
            const float step = (hi - lo) / columns, nominal = lo + j * step;
            float best = infinity, seam = nominal;
            for (const float d : {0.f,-.16f,.16f,-.31f,.31f}) {
                const float u = nominal + step * d;
                float area = 0.f, bottom = infinity;
                for (const auto f : patch) if (std::abs(angle[f] - u) < .16f * step) {
                    area += .5f * src.faces[f].twice_area;
                    bottom = std::min(bottom, (lock_face_center(src, f).z - head.z) / r);
                }
                float crease = 0.f;
                for (const auto& [az, len] : creases)
                    if (std::abs(az - u) < .16f * step) crease += len / r;
                const float score = area / (r * r) - .033f * std::min(bottom, .70f) + .030f * std::abs(d) - .025f * crease;
                if (score < best) { best = score; seam = u; }
            }
            boundaries.push_back(seam);
        }
        boundaries.push_back(hi);
        std::vector<std::vector<FaceId>> bins(columns);
        for (const auto f : patch) {
            const auto bin = std::clamp(int(std::upper_bound(boundaries.begin(), boundaries.end(), angle[f]) - boundaries.begin()) - 1, 0, columns - 1);
            bins[bin].push_back(f);
        }
        for (int j = 0; j < columns; ++j) {
            auto& faces = bins[j];
            const float area = std::accumulate(faces.begin(), faces.end(), 0.f, [&](float sum, FaceId f) { return sum + exposure[f]; });
            if (faces.size() < 10 || area < .009f * r * r) continue;
            std::ranges::sort(faces);
            const TrackMesh track(graph, faces);
            const auto angle_down = [&](Vec3f p) {
                const auto d = p - head;
                return -std::atan2(d.z, std::hypot(d.x, d.y));
            };
            AxialField field;
            for (const auto p : track.vertices) field.coordinate.push_back(angle_down(p));
            const auto [first, last] = std::ranges::minmax_element(field.coordinate);
            const float begin = *first, range = *last - begin;
            field.start = Index(first - field.coordinate.begin());
            field.finish = Index(last - field.coordinate.begin());
            field.span = range * radial;
            if (field.span < .39f * r) continue;
            for (auto& x : field.coordinate) x = (x - begin) / range;
            const auto fit_column = [&](const AxialField& axial) -> std::optional<Candidate> {
                auto pin = attachment_at(src, track.vertices[axial.start]);
                pin.score = std::max(.16f, pin.score);
                for (const bool compact : {false, true}) {
                    auto fit = measure_track(track, axial, true, &pin, compact, false, true);
                    if (!fit) continue;
                    const float len = canonical_length(src, fit->lock);
                    if (len >= .55f * r && !hairpin(fit->lock.spine_pts, .10f * r / len)) return fit;
                }
                return std::nullopt;
            };
            auto fit = fit_column(field);
            if (!fit) fit = fit_column(projected_field(track, {0.f, 0.f, -1.f}));
            if (!fit) continue;
            auto& lock = fit->lock;
            const float w = max_width(lock);
            const float factor = std::min(1.f, std::min(.225f * r, canonical_length(src, lock) / 2.11f) / w);
            for (auto& p : lock.spine_pts) {
                p.half_width_left *= factor;
                p.half_width_right *= factor;
            }
            project_lock(lock, src, fringe);
            if (canonical_length(src, lock) < .55f * r) continue;
            if (canonical_length(src, lock) < .48f * r || canonical_length(src, lock) < 2.1f * max_width(lock) ||
                lock.spine_error > .035035f * r) continue;
            candidates.push_back({std::move(lock), area});
        }
    }
    std::ranges::sort(candidates, std::greater{}, &Rescue::visible_area);
    std::vector<LockIR> rescued;
    for (auto& candidate : candidates) rescued.push_back(std::move(candidate.lock));
    return rescued;
}

void trim_covered_peel(LockIR& base, const SourceAnalysis& src, std::span<const LockIR> outer) {
    auto& s = base.spine_pts;
    const float r = src.cranial.skull_radius;
    if (s.back().position.z > src.cranial.head_center.z) return;
    const auto end = s.back().position;
    const auto head = src.cranial.head_center;
    const auto radial = unit(Vec3f{end.x - head.x, end.y - head.y, 0.f});
    float hem_z = end.z;
    for (const auto& l : outer) {
        const auto& tip = l.spine_pts.back().outer_rails[1];
        if (tip.z < end.z - .18f * r || tip.z > end.z + .10f * r ||
            std::hypot(end.x - tip.x, end.y - tip.y) > .22f * r || dot(radial, tip - end) <= .01f * r)
            continue;
        hem_z = std::max(hem_z, tip.z + .05f * r);
    }
    if (hem_z == end.z) return; // A bare rear lane retains its measured hem.
    // An arc-length haircut has no fixed vertical clearance on a curl.
    // Cut at the last actual crossing of the height above the outer tip.
    auto i = s.size() - 1;
    while (i > 1 && s[i - 1].position.z < hem_z) --i;
    const auto& a = s[i - 1]; const auto& b = s[i];
    const float dz = a.position.z - b.position.z;
    if (a.position.z < hem_z || dz <= 0.f) return;
    const float u = float(std::lerp(a.arc_u, b.arc_u, (a.position.z - hem_z) / dz));
    auto tip = interpolate_raw(s, u);
    s.erase(std::ranges::lower_bound(s, double(u), {}, &RibbonLockStation::arc_u), s.end());
    s.push_back(tip);
    refresh_arc(s, src);
}

std::filesystem::path lock_ir_dump_path() {
#ifdef ANGELO_ANYHAIR_DEBUG_DUMPS
#  ifdef _WIN32
    const auto* path = _wgetenv(L"MTG_DUMP_LOCK_IR");
#  else
    const auto* path = std::getenv("MTG_DUMP_LOCK_IR");
#  endif
    return path ? std::filesystem::path(path) : std::filesystem::path{};
#else
    return {};
#endif
}

void dump_lock_ir(const std::filesystem::path& path, const SourceAnalysis& src, const RibbonLockParseResult& result,
                  const std::optional<FlatFringe>& fringe,
                  std::span<const LockIR> rejected) {
    if (path.empty()) return;
    std::ofstream out(path);
    out.imbue(std::locale::classic());
    out << std::setprecision(9);
    const auto xyz = [&](Vec3f p) { out << '[' << p.x << ',' << p.y << ',' << p.z << ']'; };
    out << "{\"schema\":1,\"space\":\"canonical\",\"skull_radius\":" << src.cranial.skull_radius
        << ",\"front_axis\":" << int(src.frame.front_axis) << ",\"world_units_per_canonical_unit\":"
        << src.frame.world_units_per_canonical_unit << ",\"origin_world\":[" << src.frame.origin_world.x << ','
        << src.frame.origin_world.y << ',' << src.frame.origin_world.z << "],\"head_center\":";
    xyz(src.cranial.head_center);
    out << ",\"flat_fringe\":";
    if (fringe) out << "{\"z\":" << fringe->z << ",\"left\":" << fringe->left << ",\"right\":" << fringe->right << '}';
    else out << "null";
    out << ",\"face_lock_id\":[";
    for (std::size_t i = 0; i < result.face_owner.size(); ++i) out << (i ? "," : "") << result.face_owner[i];
    out << "],\"locks\":[";
    constexpr std::array names{"MainLock", "BluntFringe", "BackBaseCurtain", "Twintail", "BraidBead", "Ahoge"};
    for (std::size_t i = 0; i < result.locks.size(); ++i) {
        const auto& lock = result.locks[i];
        const auto& s = lock.spine_pts;
        out << (i ? "," : "") << "{\"lock_id\":" << i << ",\"role\":\"" << names[std::size_t(lock.role)]
            << "\",\"layer\":" << (lock.recessed_base ? 0 : 1) << ",\"owner_face_count\":" << lock.owner_faces.size()
            << ",\"length\":" << canonical_length(src, lock) << ",\"w_max\":" << max_width(lock)
            << ",\"projection_error\":" << lock.spine_error << ",\"max_turn_deg\":" << lock.max_turn_degrees << ",\"root\":";
        xyz(s.front().position);
        out << ",\"tip\":"; xyz(s.back().position);
        out << ",\"spine\":[";
        for (std::size_t j = 0; j < s.size(); ++j) { if (j) out << ','; xyz(s[j].position); }
        out << "],\"raw_width_profile\":[";
        for (std::size_t j = 0; j < s.size(); ++j) {
            if (j) out << ',';
            out << '[' << s[j].arc_u << ',' << s[j].raw_section_width << ']';
        }
        out << "]}";
    }
    if (!rejected.empty()) {
        auto ownership = result.face_owner;
        for (std::size_t i = 0; i < rejected.size(); ++i)
            for (const auto f : rejected[i].owner_faces) ownership[f] = std::int32_t(result.locks.size() + i);
        out << "],\"recognition_face_lock_id\":[";
        for (std::size_t i = 0; i < ownership.size(); ++i) out << (i ? "," : "") << ownership[i];
    }
    out << "],\"recognition_rejected\":[";
    for (std::size_t i = 0; i < rejected.size(); ++i) {
        const auto& lock = rejected[i];
        out << (i ? "," : "") << "{\"lock_id\":" << result.locks.size() + i << ",\"role\":\"" << names[std::size_t(lock.role)]
            << "\",\"length\":" << canonical_length(src, lock) << ",\"w_max\":" << max_width(lock)
            << ",\"projection_error\":" << lock.spine_error << ",\"max_turn_deg\":" << lock.max_turn_degrees
            << ",\"faces\":[";
        for (std::size_t j = 0; j < lock.owner_faces.size(); ++j) out << (j ? "," : "") << lock.owner_faces[j];
        out << "],\"spine\":[";
        for (std::size_t j = 0; j < lock.spine_pts.size(); ++j) { if (j) out << ','; xyz(lock.spine_pts[j].position); }
        out << "]}";
    }
    out << "]}\n";
    out.flush();
    if (!out) std::fprintf(stderr, "MTG_DUMP_LOCK_IR: could not write the requested dump\n");
}

} // namespace

RibbonLockParseResult parse_ribbon_locks(const SourceAnalysis& source, bool vroid, const LockFieldPrior* supplied) {
    RibbonLockParseResult result;
    IncidenceGraph graph(source, result);
    auto edge = build_edge_prior(graph, result.prior, supplied);
    result.prior.faces.resize(source.mesh.triangles.size());
    result.face_owner.assign(source.mesh.triangles.size(), invalid_id);
    if (supplied) {
        if (supplied->faces.size() != source.mesh.triangles.size())
            throw SolveError(MTG_INVALID_ARGUMENT, "Lock prior face count does not match canonical mesh");
        const auto prob = [](float p) { return p >= 0.f && p <= 1.f; };
        for (const auto& p : supplied->faces) {
            if (!prob(p.confidence) || !prob(p.abs_u) || !prob(p.v_progress) ||
                !std::ranges::all_of(p.role_probs, prob) ||
                std::abs(std::accumulate(p.role_probs.begin(), p.role_probs.end(), 0.f) - 1.f) > 1e-3f ||
                !std::isfinite(length(p.flow)) || (p.confidence > 0.f && std::abs(length(p.flow) - 1.f) > 1e-3f))
                throw SolveError(MTG_INVALID_ARGUMENT, "Invalid face tensor in lock prior");
        }
        result.prior.faces = supplied->faces;
        for (std::size_t h = 0; h < graph.twin.size(); ++h) {
            const auto g = graph.twin[h];
            if (g >= 0 && std::max(edge.cut[h], edge.cut[g]) >= .80f)
                graph.twin[h] = graph.twin[g] = invalid_id;
        }
    }
    const auto tracks = connected_tracks(graph);
    // A small number of large islands means the mesh still has many fused
    // regions. Give those regions more seeds; fragmented assets already
    // supply their own candidates and need less watershed subdivision.
    const double seed_density = 90. + std::clamp(85. - double(tracks.size()), 0., 44.) * (90. / 44.);
    const float r = source.cranial.skull_radius;
    const auto fringe = vroid ? detect_source_flat_fringe(source) : std::nullopt;
    std::vector<LockIR> locks;
    std::vector<float> confidence;
    for (const auto& faces : tracks) {
        if (faces.size() < min_track_faces) continue;
        double area = 0.;
        for (const auto f : faces) area += .5 * source.faces[f].twice_area;
        if (area < .003 * r * r) continue;
        auto parent = measure_track(graph, faces);
        const bool fused = area > .17 * graph.total_area ||
            (area > .28 * r * r && (!parent || max_width(parent->lock) > .73f * r));
        std::vector<Candidate> branches;
        // Allocate new seeds only inside actual fused regions. This does not
        // impose a card cap on already separated islands.
        const auto area_seeds = std::size_t(std::ceil(seed_density * area / graph.total_area));
        const auto max_tips = std::clamp<std::size_t>(area_seeds, 3, 64);
        if (fused) branches = split_tip_forks(graph, faces, parent ? &parent->lock : nullptr, max_tips, edge.seam, supplied);
        double resolved = 0.;
        for (const auto& b : branches) resolved += b.lock.lock_area;
        if (branches.size() >= 2 && (resolved >= .46 * area || !parent)) {
            ++result.watershed_count;
        } else {
            branches.clear();
            if (!parent) {
                const TrackMesh track(graph, faces);
                auto field = axial_field(track);
                if (field.span > .20f * r) {
                    if (track.vertices[field.start].z < track.vertices[field.finish].z) {
                        std::swap(field.start, field.finish);
                        for (auto& x : field.coordinate) x = 1.f - x;
                    }
                    auto pin = attachment_at(source, track.vertices[field.start]);
                    pin.score = std::max(.16f, pin.score);
                    parent = measure_track(track, field, true, &pin, true, false, true);
                }
            }
            if (parent) branches.push_back(std::move(*parent));
        }
        for (auto& candidate : branches) {
            classify(candidate.lock, source, fringe, supplied);
            locks.push_back(std::move(candidate.lock));
            confidence.push_back(float(candidate.confidence));
        }
    }
    detect_braid_beads(locks, source);
    const auto dump = vroid ? lock_ir_dump_path() : std::filesystem::path{};
    if (vroid) {
        for (std::size_t i = 0; i < locks.size(); ++i) {
            if (short_exempt(locks[i].role)) continue;
            for (;;) {
                auto& lock = locks[i];
                auto& spine = lock.spine_pts;
                const float l = canonical_length(source, lock);
                const auto k = hairpin(spine, .14f * r / l);
                if (!k) break;
                const double u = spine[k].arc_u;
                const float before = float(u) * l, after = float(1. - u) * l;
                // When one side of an actual reversal is subscale, the
                // continuation keeps its faces but not the backtracking
                // spur. Splitting would manufacture a forbidden micro lock.
                if ((u < .15 || before < .55f * r) && after >= .55f * r && k + 2 < spine.size()) {
                    spine.erase(spine.begin(), spine.begin() + k);
                    spine.front().tangent = unit(spine[1].position - spine.front().position);
                    lock.root_pin = attachment_at(source, spine.front().position).pin;
                    refresh_arc(spine, source);
                } else if ((u > .85 || after < .55f * r) && before >= .55f * r && lock.role != LockRole::BluntFringe) {
                    spine.resize(k + 1);
                    spine.back().tangent = unit(spine.back().position - spine[k - 1].position);
                    lock.has_terminal_apex = false;
                    refresh_arc(spine, source);
                } else {
                    LockIR tail;
                    if (!split_hairpin(source, lock, k, tail)) break;
                    const auto weight = confidence[i];
                    locks.push_back(std::move(tail));
                    confidence.push_back(weight);
                }
            }
        }
        std::vector<std::int32_t> owner(source.faces.size(), invalid_id);
        for (std::size_t i = 0; i < locks.size(); ++i)
            for (const auto f : locks[i].owner_faces) owner[f] = std::int32_t(i);
        std::size_t count = locks.size();
        std::vector<std::size_t> order(count);
        std::iota(order.begin(), order.end(), 0);
        std::ranges::sort(order, {}, [&](auto i) { return locks[i].lock_area; });
        for (const auto i : order) {
            auto& l = locks[i];
            if (short_exempt(l.role) || l.role == LockRole::BluntFringe) continue;
            const bool stub = !slender(l, source) || canonical_length(source, l) < .55f * r;
            if ((stub || count > 89) && merge_fragment(locks, i, graph, owner, !stub)) --count;
        }
    }
    for (std::size_t i = 0; i < locks.size(); ++i) {
        auto& lock = locks[i];
        if (lock.owner_faces.empty()) continue;
        const float l = canonical_length(source, lock);
        if (!short_exempt(lock.role) && (l < .55f * r || lock.lock_area < .023 * r * r || max_width(lock) < .025f * r))
            continue;
        std::optional<LockIR> projected;
        if (vroid) {
            if (lock.role == LockRole::BluntFringe && fringe) {
                measure_fringe_hem(graph, lock, *fringe);
                if (std::abs(lock.spine_pts.back().position.z - fringe->z) > .019f * r)
                    lock.role = LockRole::MainLock;
            }
            projected = lock;
            project_lock(*projected, source, fringe);
            // Try alternate triangle charts only when the measured route
            // cannot be faired within the error and turn targets. The
            // targets rank candidates; they do not gate source ownership.
            const auto rank = [&](const LockIR& value) {
                return std::tuple{!slender(value, source), value.spine_error > .035035f * r,
                    std::max(0.f, value.max_turn_degrees - 18.f), value.spine_error};
            };
            if (!slender(*projected, source) || projected->max_turn_degrees > 18.f || projected->spine_error > .035035f * r) {
                for (bool axis_chart : {false, true}) {
                    auto trial = remeasure_lock(graph, lock, axis_chart);
                    if (!trial) continue;
                    if (trial->role == LockRole::BluntFringe && fringe) measure_fringe_hem(graph, *trial, *fringe);
                    auto fitted = *trial;
                    project_lock(fitted, source, fringe);
                    if (rank(fitted) >= rank(*projected)) continue;
                    lock = std::move(*trial);
                    projected = std::move(fitted);
                    if (slender(*projected, source) && projected->max_turn_degrees <= 18.f && projected->spine_error <= .035035f * r) break;
                }
            }
            // A broad isolated section with no admissible neighbor keeps its
            // ownership, but cannot become an oval. Limit only its transverse
            // span, retaining the fitted asymmetry and thickness ratio.
            if (!slender(*projected, source)) {
                const float len = canonical_length(source, *projected);
                const float factor = len / ((len < .85f * r ? 2.4001f : 2.0001f) * max_width(*projected));
                projected->measured_width *= factor;
                for (auto& p : projected->spine_pts) {
                    p.half_width_left *= factor; p.half_width_right *= factor;
                    p.thickness_out *= factor; p.thickness_in *= factor;
                }
            }
        }
        if (projected) lock = std::move(*projected);
    }
    if (vroid) {
        std::vector<std::int32_t> owner(source.faces.size(), invalid_id);
        for (std::size_t i = 0; i < locks.size(); ++i)
            for (const auto f : locks[i].owner_faces) owner[f] = std::int32_t(i);
        for (std::size_t i = 0; i < locks.size(); ++i) {
            auto& l = locks[i];
            if (l.owner_faces.empty() || short_exempt(l.role)) continue;
            if (canonical_length(source, l) >= .55f * r) continue;
            if (!merge_fragment(locks, i, graph, owner, false)) {
                l.owner_faces.clear(); // A detached subscale section has no admissible continuation.
            }
        }
    }
    for (std::size_t i = 0; i < locks.size(); ++i) {
        auto& lock = locks[i];
        if (lock.owner_faces.empty() || (!short_exempt(lock.role) &&
            (canonical_length(source, lock) < .55f * r || lock.lock_area < .023 * r * r || max_width(lock) < .025f * r))) continue;
        const auto id = std::int32_t(result.locks.size());
        for (const auto f : lock.owner_faces) {
            if (result.face_owner[f] != invalid_id)
                throw SolveError(MTG_INTERNAL_ERROR, "Ribbon watershed assigned a face twice");
            result.face_owner[f] = id;
            if (!supplied) result.prior.faces[f] = observe_face(source, f, lock, confidence[i]);
        }
        result.coverage_ratio += lock.lock_area;
        result.confidence += lock.lock_area * confidence[i];
        result.locks.push_back(std::move(lock));
    }
    if (vroid) {
        auto rescue = rescue_frontal_locks(graph, result, fringe);
        const auto recognized = result.locks.size();
        for (auto& lock : rescue) {
            const auto id = std::int32_t(result.locks.size());
            for (const auto f : lock.owner_faces) {
                result.face_owner[f] = id;
                if (!supplied) result.prior.faces[f] = observe_face(source, f, lock, .70f);
            }
            result.coverage_ratio += lock.lock_area;
            result.confidence += .70 * lock.lock_area;
            result.locks.push_back(std::move(lock));
        }
        // On a dense style, fund the visible forehead strips by consolidating
        // redundant outer curtains, never the new fringe or an exempt strand.
        // A merge must pass the same signed-flow and subsumption test used
        // by Stage 1. If there is no match, keep the source lock.
        constexpr std::size_t outer_target = 93; // plus the recessed underlay
        if (!rescue.empty() && result.locks.size() > outer_target) {
            std::vector<std::size_t> order;
            for (std::size_t i = 0; i < recognized; ++i) {
                const auto& l = result.locks[i];
                const auto mid = l.spine_pts[l.spine_pts.size() / 2].position - source.cranial.head_center;
                if (mid.x < .10f * r && !short_exempt(l.role) && l.role != LockRole::BluntFringe) order.push_back(i);
            }
            std::ranges::sort(order, {}, [&](auto i) { return result.locks[i].lock_area; });
            auto count = result.locks.size();
            for (const auto i : order) {
                if (count <= outer_target) break;
                if (merge_fragment(result.locks, i, graph, result.face_owner, true)) --count;
            }
            std::erase_if(result.locks, [](const auto& l) { return l.owner_faces.empty(); });
            for (std::size_t i = 0; i < result.locks.size(); ++i) {
                const auto& l = result.locks[i];
                for (const auto f : l.owner_faces) {
                    result.face_owner[f] = std::int32_t(i);
                    if (!supplied) result.prior.faces[f] = observe_face(source, f, l, result.prior.faces[f].confidence);
                }
            }
        }
    }
    result.accepted_lock_count = std::uint32_t(result.locks.size());
    result.confidence /= std::max(1e-20, result.coverage_ratio);
    result.coverage_ratio /= std::max(1e-20, graph.total_area);
    if (vroid) {
        for (auto& lock : result.locks) conform_outer_rails(lock, source, fringe);
        auto base = generate_recessed_base_shell_layer0(source, fringe);
        for (auto& lock : base) {
            trim_covered_peel(lock, source, result.locks);
            project_lock(lock, source, fringe);
        }
        result.locks.insert(result.locks.end(), std::make_move_iterator(base.begin()), std::make_move_iterator(base.end()));
        dump_lock_ir(dump, source, result, fringe, {});
    }
    result.accepted = vroid ? !result.locks.empty() : result.locks.size() >= 3 && result.coverage_ratio >= .57 && result.confidence >= .70;
    if (std::getenv("MTG_RIBBON_DIAGNOSTICS"))
        std::fprintf(stderr, "LockIR: islands=%zu junction_repairs=%u watersheds=%u outer=%u base=%zu ownership=%.3f confidence=%.3f projection_rejects=%u\n",
                     tracks.size(), result.split_junction_count, result.watershed_count, result.accepted_lock_count,
                     result.locks.size() - result.accepted_lock_count, result.coverage_ratio, result.confidence, result.projection_rejected_count);
    return result;
}

} // namespace mtg
#endif
