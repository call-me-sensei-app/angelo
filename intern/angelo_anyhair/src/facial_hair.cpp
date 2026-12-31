#include <cmath> // INFINITY is used in groom_internal.hpp's pin_to_scalp declaration.
#include "facial_hair.hpp"

#include <algorithm>
#include <chrono>
#include <iomanip>
#include <limits>
#include <locale>
#include <numbers>
#include <numeric>
#include <queue>
#include <sstream>
#include <tuple>
#include <unordered_map>

namespace mtg {
namespace {

using Clock = std::chrono::steady_clock;
constexpr float inf = std::numeric_limits<float>::infinity();
constexpr Vec3f up{0, 0, 1}, front{0, 1, 0};
constexpr unsigned max_points = 64;

Vec3f operator+(Vec3f a, Vec3f b) { return {a.x+b.x, a.y+b.y, a.z+b.z}; }
Vec3f operator-(Vec3f a, Vec3f b) { return {a.x-b.x, a.y-b.y, a.z-b.z}; }
Vec3f operator*(Vec3f a, float s) { return {a.x*s, a.y*s, a.z*s}; }
float dot(Vec3f a, Vec3f b) { return a.x*b.x + a.y*b.y + a.z*b.z; }
Vec3f cross(Vec3f a, Vec3f b) { return {a.y*b.z-a.z*b.y, a.z*b.x-a.x*b.z, a.x*b.y-a.y*b.x}; }
float length(Vec3f a) { return std::sqrt(dot(a,a)); }
Vec3f unit(Vec3f a, Vec3f fallback = {}) {
    const float n = length(a);
    return n > 1e-20f && std::isfinite(n) ? a*(1.f/n) : fallback;
}
Vec3f tangent(Vec3f v, Vec3f n) { return v - n*dot(v,n); }
Vec3f lerp(Vec3f a, Vec3f b, float t) { return a + (b-a)*t; }
float clamp01(float x) { return std::clamp(x, 0.f, 1.f); }
float smooth(float x) { x = clamp01(x); return x*x*(3-2*x); }
float fallback(float x, float default_value) { return x > 0 ? x : default_value; }
float ms(Clock::time_point t) { return std::chrono::duration<float, std::milli>(Clock::now()-t).count(); }
Vec3f xyz(std::span<const float> a, std::size_t i) { return {a[3*i], a[3*i+1], a[3*i+2]}; }
Vec3f mix(const std::vector<Vec3f>& v, Triangle t, Vec3f w) {
    return v[t[0]]*w.x + v[t[1]]*w.y + v[t[2]]*w.z;
}
float mix(const std::vector<float>& v, Triangle t, Vec3f w) {
    return v[t[0]]*w.x + v[t[1]]*w.y + v[t[2]]*w.z;
}
void push(std::vector<float>& v, Vec3f p) { v.insert(v.end(), {p.x,p.y,p.z}); }

struct Bounds {
    Vec3f lo{inf, inf, inf}, hi{-inf,-inf,-inf};
    void include(Vec3f p) {
        lo = {std::min(lo.x,p.x),std::min(lo.y,p.y),std::min(lo.z,p.z)};
        hi = {std::max(hi.x,p.x),std::max(hi.y,p.y),std::max(hi.z,p.z)};
    }
    Vec3f extent() const { return hi-lo; }
};

Vec3f axis(unsigned id) {
    constexpr Vec3f directions[] = {{}, {1,0,0},{-1,0,0},{0,1,0},{0,-1,0},{0,0,1},{0,0,-1}};
    return directions[id];
}

struct Frame {
    Vec3f origin, right, forward, vertical;
    double millimeters_per_bu{};
    unsigned forward_id{}, up_id{};
    Vec3f rotate(Vec3f p) const { return right*p.x + forward*p.y + vertical*p.z; }
    Vec3f local(Vec3f p) const {
        p = p-origin;
        const float s = static_cast<float>(millimeters_per_bu);
        return {s*dot(p,right),s*dot(p,forward),s*dot(p,vertical)};
    }
    Vec3f world(Vec3f p) const { return origin + rotate(p*static_cast<float>(1/millimeters_per_bu)); }
};

struct HalfEdge { VertexId a, b; int slot; };
struct Neighbor { int slot{-1}; bool same_direction{}; };
struct Loop { std::vector<VertexId> vertices; int component, first_slot; float area{}; bool outer{}; };
struct Topology {
    CanonicalMesh mesh;
    std::vector<Neighbor> twin;
    std::vector<int> component;
    std::vector<int8_t> sign;
    std::vector<FaceId> faces;
    std::vector<std::size_t> vertex_offsets;
    std::vector<VertexId> neighbors;
    std::vector<std::pair<VertexId, int>> boundary;
    std::vector<Loop> loops;
    std::vector<bool> closed;
    unsigned nonmanifold_edges{};
};

Topology topology(const MeshView& input) {
    Topology t;
    auto& m = t.mesh;
    const auto nv = input.world_positions_xyz.size()/3, nf = input.triangle_indices.size()/3;
    m.vertices.resize(nv);
    std::vector<VertexId> order(nv), welded(nv);
    for (std::size_t i = 0; i < nv; ++i) m.vertices[i] = xyz(input.world_positions_xyz,i);
    std::iota(order.begin(), order.end(), 0);
    const auto key = [&](VertexId i) { const auto p=m.vertices[i]; return std::tuple(p.x,p.y,p.z,i); };
    std::sort(order.begin(), order.end(), [&](auto a, auto b) { return key(a)<key(b); });
    VertexId representative = -1;
    for (auto v : order) {
        const auto p = m.vertices[v];
        if (representative < 0 || p.x != m.vertices[representative].x || p.y != m.vertices[representative].y ||
            p.z != m.vertices[representative].z) representative = v;
        welded[v] = representative;
    }
    m.triangles.resize(nf);
    t.twin.resize(nf*3);
    t.component.assign(nf, -1);
    t.sign.resize(nf);
    std::vector<HalfEdge> edges;
    edges.reserve(nf*3);
    for (std::size_t f = 0; f < nf; ++f) {
        auto& tri = m.triangles[f];
        for (int k=0; k<3; ++k) tri[k] = welded[input.triangle_indices[3*f+k]];
        const auto a = m.vertices[tri[0]], b = m.vertices[tri[1]], c = m.vertices[tri[2]];
        const float twice = length(cross(b-a,c-a));
        if (!(twice > 0.f) || !std::isfinite(twice)) continue;
        t.faces.push_back(static_cast<FaceId>(f));
        for (int k=0; k<3; ++k) {
            auto [u,v] = std::minmax(tri[(k+1)%3],tri[(k+2)%3]);
            edges.push_back({u,v,static_cast<int>(3*f+k)});
        }
    }
    if (t.faces.empty()) throw SolveError(MTG_NO_GROOM,"Facial source has no nondegenerate triangles");
    std::sort(edges.begin(), edges.end(), [](auto a, auto b) { return std::tie(a.a,a.b,a.slot)<std::tie(b.a,b.b,b.slot); });
    std::vector<HalfEdge> rim;
    t.vertex_offsets.resize(nv+1);
    const auto ascending = [&](int slot) {
        const auto tri=m.triangles[slot/3];
        return tri[(slot%3+1)%3]<tri[(slot%3+2)%3];
    };
    // Compact unique edges in-place once their half-edge incidence has been recorded.
    std::size_t unique = 0;
    for (std::size_t i = 0; i < edges.size();) {
        const auto e=edges[i];
        std::size_t end=i+1;
        while (end<edges.size() && edges[end].a==e.a && edges[end].b==e.b) ++end;
        if (end-i==2) {
            const int other=edges[i+1].slot;
            const bool same=ascending(e.slot)==ascending(other);
            t.twin[e.slot]={other,same};
            t.twin[other]={e.slot,same};
        } else if (end-i==1) rim.push_back(e);
        else ++t.nonmanifold_edges;
        ++t.vertex_offsets[e.a+1];
        ++t.vertex_offsets[e.b+1];
        edges[unique++]=e;
        i=end;
    }
    std::partial_sum(t.vertex_offsets.begin(),t.vertex_offsets.end(),t.vertex_offsets.begin());
    auto cursor=t.vertex_offsets;
    t.neighbors.resize(2*unique);
    for (std::size_t i=0; i<unique; ++i) {
        const auto e=edges[i];
        t.neighbors[cursor[e.a]++]=e.b;
        t.neighbors[cursor[e.b]++]=e.a;
    }
    std::vector<FaceId> queue;
    for (const auto start : t.faces) {
        if (t.sign[start]) continue;
        const int id=static_cast<int>(t.closed.size());
        t.closed.push_back(true);
        t.sign[start]=1;
        t.component[start]=id;
        queue.clear(); queue.push_back(start);
        for (std::size_t j=0; j<queue.size(); ++j) {
            const auto f=queue[j];
            for (int k=0; k<3; ++k) {
                const auto edge=t.twin[3*f+k];
                if (edge.slot<0) { t.closed[id]=false; continue; }
                const FaceId g=edge.slot/3;
                const int s=edge.same_direction ? -t.sign[f] : t.sign[f];
                if (!t.sign[g]) {
                    t.sign[g]=static_cast<int8_t>(s);
                    t.component[g]=id;
                    queue.push_back(g);
                } else if (t.sign[g]!=s) {
                    throw SolveError(MTG_NO_GROOM,"Facial source has a nonorientable sheet");
                }
            }
        }
    }
    std::vector<std::array<int,2>> incidence(nv, {-1,-1});
    for (std::size_t i=0; i<rim.size(); ++i) {
        const auto e=rim[i];
        const int id=t.component[e.slot/3];
        for (auto v : {e.a,e.b}) {
            t.boundary.emplace_back(v,id);
            auto& ends=incidence[v];
            if (ends[0]<0) ends[0]=static_cast<int>(i);
            else if (ends[1]==-1) ends[1]=static_cast<int>(i);
            else ends[1]=-2;
        }
    }
    std::vector<bool> visited(rim.size());
    for (std::size_t i=0; i<rim.size(); ++i) {
        if (visited[i]) continue;
        const auto first=rim[i];
        Loop loop{{},t.component[first.slot/3],first.slot};
        auto v=first.a;
        int edge=static_cast<int>(i);
        while (edge>=0 && !visited[edge]) {
            visited[edge]=true;
            loop.vertices.push_back(v);
            const auto e=rim[edge];
            v=e.a==v ? e.b : e.a;
            if (v==first.a) break;
            const auto ends=incidence[v];
            if (ends[1]<0) break;
            edge=ends[0]==edge ? ends[1] : ends[0];
        }
        if (v==first.a && incidence[v][1]>=0 && loop.vertices.size()>=3) t.loops.push_back(std::move(loop));
    }
    return t;
}

Vec3f face_area_normal(const CanonicalMesh& m, FaceId f) {
    const auto t=m.triangles[f];
    return cross(m.vertices[t[1]]-m.vertices[t[0]],m.vertices[t[2]]-m.vertices[t[0]]);
}

Frame frame_for(const Topology& t, const MtgFacialGroomConfig& o) {
    Frame frame{};
    const auto& m=t.mesh;
    Bounds bounds;
    for (auto f : t.faces) for (auto v : m.triangles[f]) bounds.include(m.vertices[v]);
    const auto extent=bounds.extent();
    if (!(length(extent)>1e-10f) || !std::isfinite(length(extent)))
        throw SolveError(MTG_INVALID_ARGUMENT,"Facial source scale is outside the supported numeric range");
    frame.origin=bounds.lo+extent*.5f;
    frame.up_id=o.up_axis ? o.up_axis : static_cast<unsigned>(MTG_FACIAL_AXIS_POS_Z);
    frame.vertical=axis(frame.up_id);
    frame.forward_id=o.forward_axis;
    if (frame.forward_id && std::abs(dot(axis(frame.forward_id),frame.vertical))>.5f)
        throw SolveError(MTG_INVALID_ARGUMENT,"Facial forward and up must be perpendicular");
    if (!frame.forward_id) {
        double best=-std::numeric_limits<double>::infinity();
        const bool volumetric=(o.flags&MTG_FACIAL_FLAG_FORCE_CLOSED_VOLUME) ||
            (!(o.flags&MTG_FACIAL_FLAG_FORCE_OPEN_SHELL) &&
             std::all_of(t.closed.begin(),t.closed.end(),[](bool closed){return closed;}));
        std::vector<double> volume(t.closed.size()), lateral_convexity(t.closed.size()), component_area(t.closed.size());
        std::vector<Vec3f> component_flux(t.closed.size());
        double area=0;
        for (auto f : t.faces) {
            const auto tri=m.triangles[f];
            const auto p=(m.vertices[tri[0]]+m.vertices[tri[1]]+m.vertices[tri[2]])*(1.f/3)-frame.origin;
            const auto n=face_area_normal(m,f)*static_cast<float>(t.sign[f]);
            const auto id=t.component[f];
            const float weight=length(n);
            volume[id]+=dot(n,p);
            component_flux[id]=component_flux[id]+n;
            component_area[id]+=weight;
            area+=weight;
        }
        Vec3f flux{};
        if (!volumetric) {
            // Use the dominant sheet's unsigned normal consensus to choose a
            // lateral measurement axis. Curvature then resolves normal polarity
            // without considering rear ray escape or the signed cavity volume.
            const auto dominant=static_cast<std::size_t>(std::max_element(component_area.begin(),component_area.end())-
                                                         component_area.begin());
            unsigned candidate=0;
            float maximum=-1;
            for (unsigned id : {1u,3u,5u}) {
                if (std::abs(dot(axis(id),frame.vertical))>.5f) continue;
                const float strength=std::abs(dot(component_flux[dominant],axis(id)));
                if (strength>maximum) { maximum=strength; candidate=id; }
            }
            const auto right=cross(axis(candidate),frame.vertical);
            for (auto f : t.faces) if (!t.closed[t.component[f]]) {
                const auto tri=m.triangles[f];
                const auto p=(m.vertices[tri[0]]+m.vertices[tri[1]]+m.vertices[tri[2]])*(1.f/3)-frame.origin;
                const auto n=face_area_normal(m,f)*static_cast<float>(t.sign[f]);
                lateral_convexity[t.component[f]]+=static_cast<double>(dot(n,right))*dot(p,right);
            }
            for (std::size_t id=0;id<t.closed.size();++id) if (!t.closed[id]) {
                const double bound=component_area[id]*std::abs(dot(extent,right))*.001;
                const float sign=lateral_convexity[id]<-bound ? -1.f : 1.f;
                flux=flux+component_flux[id]*sign;
            }
        }
        for (unsigned id=1; id<=6; ++id) {
            const auto forward=axis(id);
            if (std::abs(dot(forward,frame.vertical))>.5f) continue;
            const auto right=cross(forward,frame.vertical);
            const float width=std::max(1e-10f,std::abs(dot(extent,right)));
            double exposure=0, anatomy=0;
            for (auto f : t.faces) {
                const auto tri=m.triangles[f];
                const auto p=(m.vertices[tri[0]]+m.vertices[tri[1]]+m.vertices[tri[2]])*(1.f/3)-frame.origin;
                auto n=face_area_normal(m,f)*static_cast<float>(t.sign[f]);
                if (volume[t.component[f]]<0) n=n*-1;
                const double facing=std::max(0.f,dot(n,forward));
                exposure+=std::abs(dot(n,forward));
                const float central=1-clamp01(2*std::abs(dot(p,right))/width);
                anatomy+=facing*central*dot(p,forward)/width;
            }
            const double score=volumetric ? (exposure*.18+anatomy)/area
                                         : (dot(flux,forward)+.10*exposure)/area;
            if (score>best) { best=score; frame.forward_id=id; }
        }
        if (!volumetric && length(tangent(flux,frame.vertical))<area*.065)
            throw SolveError(MTG_AMBIGUOUS_FRONT,"Open facial sheet needs an explicit forward axis");
    }
    frame.forward=axis(frame.forward_id);
    frame.right=cross(frame.forward,frame.vertical);
    const double width=std::abs(dot(extent,frame.right));
    frame.millimeters_per_bu=(o.auto_scale_normalize ? 145./std::max(width,1e-12) : 1000.) *
        fallback(o.manual_scale_mult,1);
    const double span=frame.millimeters_per_bu*length(extent);
    if (width<1e-10 || !(span>=.01 && span<=1e6))
        throw SolveError(MTG_INVALID_ARGUMENT,"Facial width or calibrated extent is outside the supported range");
    return frame;
}

struct Mouth {
    std::vector<Vec3f> rim;
    Bounds box;
    float center_x{}, center_z{}, half_width{};
    std::array<std::vector<std::size_t>, 64> rows;
    int row(float z) const {
        return static_cast<int>(std::clamp((z-box.lo.z)/std::max(box.extent().z,1e-5f)*64,0.f,63.f));
    }
    void index() {
        for (std::size_t i=0; i<rim.size(); ++i) {
            const auto a=rim[i], b=rim[(i+1)%rim.size()];
            for (int j=row(std::min(a.z,b.z)); j<=row(std::max(a.z,b.z)); ++j) rows[j].push_back(i);
        }
    }
    bool active() const { return !rim.empty(); }
};

float planar_turn(Vec3f a, Vec3f b, Vec3f p) { return (b.x-a.x)*(p.z-a.z)-(b.z-a.z)*(p.x-a.x); }
float segment_distance_sq(Vec3f p, Vec3f a, Vec3f b) {
    const auto e=b-a;
    const auto d=p-(a+e*clamp01(dot(p-a,e)/std::max(dot(e,e),1e-20f)));
    return dot(d,d);
}
float planar_distance_sq(Vec3f p, Vec3f a, Vec3f b) {
    p.y=a.y=b.y=0;
    return segment_distance_sq(p,a,b);
}
bool in_mouth(const Mouth& mouth, Vec3f p, float setback) {
    if (!mouth.active() || p.x<mouth.box.lo.x-setback || p.x>mouth.box.hi.x+setback ||
        p.z<mouth.box.lo.z-setback || p.z>mouth.box.hi.z+setback) return false;
    bool inside=false;
    for (int row=mouth.row(p.z-setback); row<=mouth.row(p.z+setback); ++row) {
        for (auto i : mouth.rows[row]) {
            const auto a=mouth.rim[i], b=mouth.rim[(i+1)%mouth.rim.size()];
            if (planar_distance_sq(p,a,b)<=setback*setback) return true;
            if (row==mouth.row(p.z) && (a.z>p.z)!=(b.z>p.z) &&
                p.x<a.x+(b.x-a.x)*(p.z-a.z)/(b.z-a.z)) inside=!inside;
        }
    }
    return inside;
}

bool mouth_segment(const Mouth& mouth, Vec3f a, Vec3f b, float clearance) {
    if (!mouth.active() || std::max(a.x,b.x)<mouth.box.lo.x-clearance ||
        std::min(a.x,b.x)>mouth.box.hi.x+clearance || std::max(a.z,b.z)<mouth.box.lo.z-clearance ||
        std::min(a.z,b.z)>mouth.box.hi.z+clearance) return false;
    if (in_mouth(mouth,a,clearance) || in_mouth(mouth,b,clearance)) return true;
    for (int row=mouth.row(std::min(a.z,b.z)-clearance); row<=mouth.row(std::max(a.z,b.z)+clearance); ++row) {
        for (auto i : mouth.rows[row]) {
            const auto c=mouth.rim[i], d=mouth.rim[(i+1)%mouth.rim.size()];
            if (std::max(c.x,d.x)<std::min(a.x,b.x)-clearance || std::min(c.x,d.x)>std::max(a.x,b.x)+clearance ||
                std::max(c.z,d.z)<std::min(a.z,b.z)-clearance || std::min(c.z,d.z)>std::max(a.z,b.z)+clearance) continue;
            const float ac=planar_turn(a,b,c), ad=planar_turn(a,b,d);
            const float ca=planar_turn(c,d,a), cb=planar_turn(c,d,b);
            if ((ac<0)!=(ad<0) && (ca<0)!=(cb<0)) return true;
            if (std::min({planar_distance_sq(a,c,d),planar_distance_sq(b,c,d),
                          planar_distance_sq(c,a,b),planar_distance_sq(d,a,b)})<=clearance*clearance) return true;
        }
    }
    return false;
}

Mouth find_mouth(Topology& t, const Bounds& bounds, std::span<const Vec3f> normals) {
    const auto extent=bounds.extent();
    std::vector<std::size_t> outer(t.closed.size(),t.loops.size());
    for (std::size_t i=0; i<t.loops.size(); ++i) {
        auto& loop=t.loops[i];
        double area=0;
        for (std::size_t j=0; j<loop.vertices.size(); ++j) {
            const auto a=t.mesh.vertices[loop.vertices[j]], b=t.mesh.vertices[loop.vertices[(j+1)%loop.vertices.size()]];
            area+=static_cast<double>(a.x)*b.z-static_cast<double>(a.z)*b.x;
        }
        loop.area=static_cast<float>(std::abs(area)*.5);
        auto& largest=outer[loop.component];
        if (largest==t.loops.size() || loop.area>t.loops[largest].area) largest=i;
    }
    for (auto i : outer) if (i<t.loops.size()) t.loops[i].outer=true;
    Mouth mouth;
    float best=0;
    for (const auto& loop : t.loops) {
        if (loop.outer || loop.area<extent.x*extent.z*.003f) continue;
        Bounds box;
        Vec3f moment{}, area_vector{};
        float perimeter=0, facing=0;
        // Arc weights keep a finely tessellated corner from moving the lip center.
        for (std::size_t j=0; j<loop.vertices.size(); ++j) {
            const auto v=loop.vertices[j], w=loop.vertices[(j+1)%loop.vertices.size()];
            const auto a=t.mesh.vertices[v], b=t.mesh.vertices[w];
            box.include(a);
            const float ds=length(b-a);
            perimeter+=ds;
            moment=moment+(a+b)*(.5f*ds);
            facing+=(normals[v].y+normals[w].y)*(.5f*ds);
            area_vector=area_vector+cross(a,b);
        }
        // Recover the incident face winding from the sorted first edge. An
        // interior rim has the opposite area normal to its surrounding sheet.
        const auto f=loop.first_slot/3;
        const bool aligned=t.mesh.triangles[f][(loop.first_slot%3+1)%3]==loop.vertices.front();
        const float inward=unit(area_vector).y*t.sign[f]*(aligned ? -1.f : 1.f);
        if (inward<.65f || facing<.18f*perimeter) continue;
        const auto centroid=moment*(1/perimeter);
        const auto c=(box.lo+box.hi)*.5f, e=box.extent();
        // Frame origin is the bounds midpoint. Reject ear cuts, hat/neck
        // seams and collapsed slits even if their XZ projection looks central.
        if (std::abs(centroid.x)>.105f*extent.x || box.lo.x>=0 || box.hi.x<=0 ||
            centroid.z<bounds.lo.z+.36f*extent.z || centroid.z>bounds.lo.z+.88f*extent.z ||
            box.hi.z>bounds.hi.z-.025f*extent.z || centroid.y<bounds.lo.y+.53f*extent.y ||
            e.x<.12f*extent.x || e.x>.62f*extent.x || e.z>.36f*extent.z ||
            e.z<.09f*e.x || e.z>1.05f*e.x || loop.area<.3f*e.x*e.z) continue;
        const float score=loop.area*(1-.8f*std::abs(c.x)/extent.x);
        if (score<=best) continue;
        best=score;
        mouth.rim.clear();
        for (auto v : loop.vertices) mouth.rim.push_back(t.mesh.vertices[v]);
        mouth.box=box;
        mouth.center_x=c.x;
        mouth.center_z=c.z;
        mouth.half_width=e.x*.5f;
    }
    if (mouth.active()) mouth.index();
    return mouth;
}

Vec3f mouth_rim_direction(const Mouth& mouth, Vec3f p, Vec3f desired, float reach) {
    Vec3f direction{};
    float closest=reach*reach;
    for (int row=mouth.row(p.z-reach);row<=mouth.row(p.z+reach);++row) {
        for (auto i : mouth.rows[row]) {
            const auto a=mouth.rim[i], b=mouth.rim[(i+1)%mouth.rim.size()];
            const float distance=planar_distance_sq(p,a,b);
            if (distance>=closest) continue;
            closest=distance;
            direction=unit(b-a);
        }
    }
    if (dot(desired,direction)<0) direction=direction*-1;
    const float influence=1-smooth(std::sqrt(closest)/reach);
    return lerp(desired,direction,.83f*influence);
}

using DistanceQueue = std::priority_queue<std::pair<float,VertexId>,
    std::vector<std::pair<float,VertexId>>, std::greater<std::pair<float,VertexId>>>;
std::vector<float> geodesic(const Topology& t, std::span<const VertexId> seeds, float cap) {
    std::vector<float> d(t.mesh.vertices.size(),cap);
    DistanceQueue q;
    for (auto v : seeds) if (d[v]!=0) { d[v]=0; q.emplace(0.f,v); }
    while (!q.empty()) {
        const auto [distance,v]=q.top(); q.pop();
        if (distance!=d[v]) continue;
        for (auto i=t.vertex_offsets[v]; i<t.vertex_offsets[v+1]; ++i) {
            const auto u=t.neighbors[i];
            const float next=distance+length(t.mesh.vertices[v]-t.mesh.vertices[u]);
            if (next<d[u]) { d[u]=next; q.emplace(next,u); }
        }
    }
    return d;
}

std::vector<Vec3f> smooth_field(const Topology& t, std::vector<Vec3f> field,
        std::span<const uint8_t> fixed, float scale, unsigned passes, unsigned threads) {
    std::vector<Vec3f> swap(field.size());
    for (unsigned pass=0; pass<passes; ++pass) {
        parallel_ranges(field.size(),threads,8192,[&](auto first, auto last) {
            for (auto i=first; i<last; ++i) {
                if (!fixed.empty() && fixed[i]) { swap[i]=field[i]; continue; }
                Vec3f sum=field[i]; float total=1;
                for (auto j=t.vertex_offsets[i]; j<t.vertex_offsets[i+1]; ++j) {
                    const auto v=t.neighbors[j];
                    const auto e=t.mesh.vertices[v]-t.mesh.vertices[i];
                    const float w=1.f/(1+dot(e,e)/scale);
                    sum=sum+field[v]*w; total+=w;
                }
                swap[i]=sum*(1/total);
            }
        });
        field.swap(swap);
    }
    return field;
}

struct Field {
    Mouth mouth;
    std::vector<Vec3f> normal, smooth_normal, direction;
    std::vector<float> edge_distance, mouth_distance, mustache, inflow, prominence;
    std::vector<uint8_t> rim;
};

Field build_field(Topology& t, const Bounds& bounds, unsigned threads) {
    Field field;
    const auto& m=t.mesh;
    const auto nv=m.vertices.size();
    std::vector<double> orientation(t.closed.size());
    for (auto f : t.faces) {
        const auto tri=m.triangles[f];
        const auto n=face_area_normal(m,f)*static_cast<float>(t.sign[f]);
        orientation[t.component[f]]+=t.closed[t.component[f]] ?
            dot(m.vertices[tri[0]]+m.vertices[tri[1]]+m.vertices[tri[2]],n) : n.y;
    }
    field.normal.resize(nv);
    for (auto f : t.faces) {
        if (orientation[t.component[f]]<0) t.sign[f]=static_cast<int8_t>(-t.sign[f]);
        const auto n=face_area_normal(m,f)*static_cast<float>(t.sign[f]);
        for (auto v : m.triangles[f]) field.normal[v]=field.normal[v]+n;
    }
    for (auto& n : field.normal) n=unit(n,front);
    const auto band=smooth_field(t,field.normal,{},.7f,3,threads);
    field.smooth_normal=smooth_field(t,band,{},3.f,5,threads);
    for (auto& n : field.smooth_normal) n=unit(n,front);
    field.mouth=find_mouth(t,bounds,field.smooth_normal);
    const auto& mouth=field.mouth;
    field.rim.resize(nv);
    for (const auto& [v,id] : t.boundary) { (void)id; field.rim[v]=1; }
    std::vector<VertexId> edge, lip;
    for (const auto& loop : t.loops) {
        if (loop.outer) edge.insert(edge.end(),loop.vertices.begin(),loop.vertices.end());
        if (mouth.active() && loop.vertices.size()==mouth.rim.size() &&
            length(m.vertices[loop.vertices.front()]-mouth.rim.front())==0)
            lip.insert(lip.end(),loop.vertices.begin(),loop.vertices.end());
    }
    if (edge.empty()) for (const auto& [v,id] : t.boundary) { (void)id; edge.push_back(v); }
    // A watertight volume has no topological rim. Seed the source-facing patch
    // seam used by its binding chart so closed beards receive the same local
    // inflow feather field as open-shell sculpts.
    std::vector<int> vertex_component(nv,-1);
    for (auto f : t.faces) for (auto v : m.triangles[f]) vertex_component[v]=t.component[f];
    for (VertexId v=0;v<static_cast<VertexId>(nv);++v) {
        const auto component=vertex_component[v];
        if (component<0 || !t.closed[component]) continue;
        const bool patch=field.smooth_normal[v].y<=-.28f;
        for (auto j=t.vertex_offsets[v];j<t.vertex_offsets[v+1];++j) {
            const auto u=t.neighbors[j];
            if (patch!=(field.smooth_normal[u].y<=-.28f)) {
                edge.push_back(v);
                edge.push_back(u);
            }
        }
    }
    const auto extent=bounds.extent();
    // Cap Dijkstra to the only distances used by density/length and mouth flow.
    field.edge_distance=geodesic(t,edge,std::max(14.f,extent.x*.14f));
    field.mouth_distance=geodesic(t,lip,std::max(12.f,extent.x*.20f));
    // The highest point of a wrap can be behind the ears. Locate the crest
    // on the protruding central face instead, independent of neck length.
    const float width=extent.x;
    const float depth=std::max(extent.y,.01f*width);
    const auto frontal=[&](Vec3f p) {
        return smooth((.45f*depth-(bounds.hi.y-p.y))/(.25f*depth));
    };
    float crest=bounds.lo.z;
    if (!mouth.active()) for (std::size_t i=0;i<nv;++i) {
        const auto p=m.vertices[i];
        if (t.vertex_offsets[i]!=t.vertex_offsets[i+1] && std::abs(p.x)<.13f*width && frontal(p)>.5f)
            crest=std::max(crest,p.z);
    }
    field.mustache.resize(nv);
    field.prominence.resize(nv);
    field.direction.resize(nv);
    parallel_ranges(nv,threads,4096,[&](auto first, auto last) {
        for (auto i=first; i<last; ++i) {
            const auto p=m.vertices[i], n=field.smooth_normal[i];
            const float x=2*p.x/std::max(extent.x,.01f);
            const float rise=clamp01((p.z-bounds.lo.z)/std::max(extent.z,.01f));
            Vec3f aim{-.36f*x*(1-rise),.10f+.23f*(1-rise),-1.f};
            if (mouth.active()) {
                const float dx=p.x-mouth.center_x, dz=p.z-mouth.center_z;
                const float reach=std::max(5.f,extent.x*.13f);
                const float influence=1-smooth(field.mouth_distance[i]/reach);
                const float sign=dx<0 ? -1.f : 1.f;
                if (dz>=0) {
                    const float above=smooth(dz/std::max(1.f,extent.z*.11f));
                    const float corner=smooth(std::abs(dx)/std::max(1.f,mouth.half_width));
                    const float divergence=sign*(.20f+.80f*smooth(std::abs(dx)/std::max(.3f,extent.x*.032f)));
                    field.mustache[i]=influence*(1-.8f*corner)*above;
                    aim=lerp(aim,{1.48f*divergence,.14f,-.16f-.58f*corner-.25f*above},influence);
                } else {
                    const float below_lip=mouth.box.lo.z-p.z;
                    const float patch=smooth((below_lip+1.f)/2.5f)*
                        (1-smooth((below_lip-7.f)/5.f))*
                        (1-smooth(std::abs(dx)/std::max(1.f,mouth.half_width*.38f)));
                    field.mustache[i]=influence*.85f*patch;
                    aim=lerp(aim,{.10f*sign,.18f,-1.f},influence*patch);
                }
                if (influence>0 && (dz>=0 || std::abs(dx)>mouth.half_width*.78f))
                    aim=mouth_rim_direction(mouth,p,aim,std::min(5.f,reach));
            } else {
                const float below=(crest-p.z)/width;
                const float wing=smooth((std::abs(x)-.24f)/.34f);
                const float band_weight=smooth((rise-.32f)/.20f)*smooth((below+.10f)/.08f)*
                    (1-smooth((below-.085f)/.15f));
                const float lip=frontal(p)*band_weight*(1-wing);
                field.mustache[i]=lip;
                const float split=std::clamp(x/.065f,-1.f,1.f);
                aim=lerp(aim,{1.65f*split,.22f,-.25f-.60f*wing},lip);
            }
            const auto u=unit(tangent(aim,n),unit(tangent(Vec3f{1,0,0},n),up));
            const auto v=unit(cross(n,u));
            // Normal-gradient structure tensor. The low-energy eigenline runs
            // along the relief ridge. Align its polarity to the anatomical flow.
            float aa=0, ab=0, bb=0, weight=0, turning=0, span_sq=0;
            for (auto j=t.vertex_offsets[i]; j<t.vertex_offsets[i+1]; ++j) {
                const auto k=t.neighbors[j];
                const auto delta=tangent(m.vertices[k]-p,n);
                const float d=length(delta);
                if (d<1e-5f) continue;
                const auto dn=(field.normal[k]-field.normal[i])*.62f+(band[k]-band[i])*.38f;
                // Signed normal divergence in inverse mm. A convex crest opens
                // the normals; a trough closes them. Ignore broad facial curvature.
                turning+=dot(dn,delta);
                span_sq+=dot(delta,delta);
                const float slope=std::min(4.f,length(dn)/d);
                const float w=slope*slope/(1+d*d);
                const float a=dot(delta,u)/d, b=dot(delta,v)/d;
                aa+=w*a*a; ab+=w*a*b; bb+=w*b*b; weight+=1;
            }
            const float curvature=turning/std::max(span_sq,1e-8f);
            field.prominence[i]=std::copysign(smooth((std::abs(curvature)-.017f)/.095f),curvature);
            const float coherence=std::hypot(aa-bb,2*ab)/std::max(aa+bb,1e-12f);
            // Rotate the strong gradient by 90 degrees, then resolve its sign.
            const float angle=.5f*std::atan2(2*ab,aa-bb);
            auto ridge=u*(-std::sin(angle))+v*std::cos(angle);
            if (dot(ridge,u)<0) ridge=ridge*-1;
            const float blend=.54f*coherence*smooth((aa+bb)/std::max(weight,.01f)*2.4f);
            field.direction[i]=unit(lerp(u,ridge,blend),u);
        }
    });
    auto smoothed=smooth_field(t,field.direction,{},.85f,2,threads);
    parallel_ranges(nv,threads,8192,[&](auto first, auto last) {
        for (auto i=first; i<last; ++i)
            field.direction[i]=unit(tangent(smoothed[i],field.smooth_normal[i]),field.direction[i]);
    });
    field.inflow.resize(nv);
    parallel_ranges(nv,threads,8192,[&](auto first, auto last) {
        for (auto i=first; i<last; ++i) {
            const auto p=m.vertices[i], n=field.smooth_normal[i];
            Vec3f gradient{};
            for (auto j=t.vertex_offsets[i]; j<t.vertex_offsets[i+1]; ++j) {
                const auto k=t.neighbors[j];
                const auto edge=tangent(m.vertices[k]-p,n);
                const float ds=dot(edge,edge);
                if (ds>1e-10f)
                    gradient=gradient+edge*((field.edge_distance[k]-field.edge_distance[i])/ds);
            }
            field.inflow[i]=smooth((dot(field.direction[i],unit(gradient))-.08f)/.62f);
        }
    });
    return field;
}

struct Skin {
    ScalpSurface chart;
    // Correspondence from the unchanged source face domain to a proxy face.
    std::vector<FaceId> source_to_chart, chart_to_source;
    std::size_t uv_fallback_faces{};
    std::size_t proxy_relaxed_vertices{}, proxy_raw_fallback_vertices{};
    bool authored{};
};

void build_tree(ScalpSurface& surface, unsigned threads) {
    std::vector<FaceId> faces(surface.mesh.triangles.size());
    std::iota(faces.begin(),faces.end(),0);
    surface.bvh=build_sah_bvh(surface.mesh,faces,threads);
    // Enables the shared two-sided sheet query. Chart provenance is separate.
    surface.is_explicit=true;
}

Vec2f planar_uv(Vec3f p, const Bounds& bounds) {
    return {clamp01((p.x-bounds.lo.x)/std::max(.001f,bounds.extent().x)),
            clamp01((p.z-bounds.lo.z)/std::max(.001f,bounds.extent().z))};
}

void atlas_projection_folds(Skin& skin) {
    auto& chart=skin.chart;
    auto& mesh=chart.mesh;
    std::vector<FaceId> folded;
    for (std::size_t i=0;i<mesh.triangles.size();++i) {
        const auto n=face_area_normal(mesh,static_cast<FaceId>(i));
        if (!(n.y > length(n)*.002f)) folded.push_back(static_cast<FaceId>(i));
    }
    skin.uv_fallback_faces=folded.size();
    if (folded.empty()) return;

    // Retain a continuous projected chart over the facial patch. Give folds
    // and edge-on triangles separate tiles so they cannot alias the main UVs.
    constexpr float main_width=.78f, tile_start=.80f, tile_width=.20f;
    for (auto& uv : chart.vertex_uv) uv.x*=main_width;
    const auto tiles=static_cast<unsigned>(std::ceil(std::sqrt(float(folded.size()))));
    const float step=1.f/tiles;
    for (std::size_t i=0;i<folded.size();++i) {
        auto& tri=mesh.triangles[folded[i]];
        const auto original=tri;
        const float column=static_cast<float>(i%tiles), row=static_cast<float>(i/tiles);
        for (unsigned k=0;k<3;++k) {
            tri[k]=static_cast<VertexId>(mesh.vertices.size());
            const auto local=mesh.vertices[original[k]], world=chart.world_vertices[original[k]];
            mesh.vertices.push_back(local);
            chart.world_vertices.push_back(world);
            chart.vertex_uv.push_back({tile_start+tile_width*step*(column+(k==1?.88f:.12f)),
                                        step*(row+(k==2?.88f:.12f))});
        }
    }
}

void finish_chart(Skin& s, const Frame& frame, const Bounds& bounds, unsigned threads) {
    auto& chart=s.chart;
    if (chart.mesh.triangles.empty()) throw SolveError(MTG_NO_GROOM,"No usable facial binding patch");
    if (!s.authored) {
        chart.world_vertices.reserve(chart.mesh.vertices.size());
        chart.vertex_uv.reserve(chart.mesh.vertices.size());
        for (auto& p : chart.mesh.vertices) {
            const auto world=frame.world(p);
            chart.world_vertices.push_back(world);
            p=frame.local(world);
            chart.vertex_uv.push_back(planar_uv(p,bounds));
        }
        atlas_projection_folds(s);
    }
    build_tree(chart,threads);
}

Skin authored_skin(const ExplicitScalpInput& base, const Frame& frame, const Bounds& bounds, unsigned threads) {
    struct Key {
        int vertex;
        uint32_t u,v;
        bool operator==(const Key&) const = default;
    };
    struct Hash {
        std::size_t operator()(const Key& key) const {
            auto x=uint64_t(key.vertex)*0xbf58476d1ce4e5b9ull;
            x^=uint64_t(key.u)*0x94d049bb133111ebull;
            x^=uint64_t(key.v)*0x9e3779b97f4a7c15ull;
            return static_cast<std::size_t>(x^(x>>32));
        }
    };
    Skin skin;
    skin.authored=true;
    auto& chart=skin.chart;
    std::unordered_map<Key,VertexId,Hash> vertices;
    const std::array<int,3> corner=base.flip_normals ? std::array{0,2,1} : std::array{0,1,2};
    for (std::size_t f=0; f<base.triangle_indices.size()/3; ++f) {
        if (!base.face_mask.empty() && !base.face_mask[f]) continue;
        std::array<Vec3f,3> world, local;
        for (int k=0;k<3;++k) {
            world[k]=xyz(base.world_positions_xyz,base.triangle_indices[3*f+corner[k]]);
            local[k]=frame.local(world[k]);
            if (!(length(local[k])<1e8f))
                throw SolveError(MTG_INVALID_ARGUMENT,"Facial skin is outside numeric range");
        }
        const float area=length(cross(local[1]-local[0],local[2]-local[0]));
        if (!(area>1e-10f) || !std::isfinite(area)) continue;
        Triangle tri{};
        for (int k=0;k<3;++k) {
            const auto uv_index=6*f+2*corner[k];
            const auto uv=base.triangle_uv.empty() ? planar_uv(local[k],bounds)
                : Vec2f{base.triangle_uv[uv_index],base.triangle_uv[uv_index+1]};
            if (!std::isfinite(uv.x) || !std::isfinite(uv.y))
                throw SolveError(MTG_INVALID_ARGUMENT,"Facial base UVs must be finite");
            const Key key{base.triangle_indices[3*f+corner[k]],std::bit_cast<uint32_t>(uv.x),std::bit_cast<uint32_t>(uv.y)};
            const auto [it,added]=vertices.try_emplace(key,static_cast<VertexId>(chart.mesh.vertices.size()));
            tri[k]=it->second;
            if (added) {
                chart.mesh.vertices.push_back(local[k]);
                chart.world_vertices.push_back(world[k]);
                chart.vertex_uv.push_back(uv);
            }
        }
        chart.mesh.triangles.push_back(tri);
        ScalpFaceBinding binding{};
        binding.original_triangle=static_cast<FaceId>(f);
        binding.original_corners={0,static_cast<uint8_t>(corner[1]),static_cast<uint8_t>(corner[2])};
        chart.face_binding.push_back(binding);
    }
    finish_chart(skin,frame,bounds,threads);
    return skin;
}

// Test signed area in the source tangent plane, not in the frontal UV view.
// Smoothing a ridge can legitimately change the sign of its Y projection;
// atlas_projection_folds handles side/back-facing triangles independently.
void repair_inset(const Topology& source, const Field& field, std::span<const Vec3f> smooth_positions,
                  Skin& skin, unsigned threads) {
    const auto& mesh=source.mesh;
    auto& positions=skin.chart.mesh.vertices;
    const auto folded=[&](FaceId f) {
        const auto tri=mesh.triangles[f];
        const auto a=face_area_normal(mesh,f);
        const auto b=cross(positions[tri[1]]-positions[tri[0]],positions[tri[2]]-positions[tri[0]]);
        return dot(a,b)<=.12f*dot(a,a);
    };
    std::vector<uint8_t> dirty(mesh.triangles.size());
    const auto check=[&](std::span<const FaceId> faces) {
        // Both the original and the recheck lists have unique face IDs.
        parallel_ranges(faces.size(),threads,8192,[&](auto first,auto last) {
            for (auto i=first;i<last;++i) dirty[faces[i]]=folded(faces[i]);
        });
    };
    check(source.faces);
    if (std::find(dirty.begin(),dirty.end(),1)==dirty.end()) return;

    // Keep an incident-corner list so a stubborn patch never triggers another
    // whole-mesh pass (or a whole-mesh reset). Include non-manifold fans too.
    std::vector<int> head(positions.size(),-1), next(3*mesh.triangles.size());
    std::vector<FaceId> faces;
    for (auto f : source.faces) {
        if (dirty[f]) faces.push_back(f);
        for (int k=0;k<3;++k) {
            auto& first=head[mesh.triangles[f][k]];
            next[3*f+k]=first;
            first=3*f+k;
        }
    }
    std::vector<uint8_t> level(positions.size()), marked(positions.size());
    std::vector<VertexId> patch;
    while (!faces.empty()) {
        // Jacobi update: a vertex shared by several bad faces moves only once.
        patch.clear();
        for (auto f : faces) {
            if (!dirty[f]) continue;
            dirty[f]=0;
            for (auto v : mesh.triangles[f]) {
                if (field.rim[v] || marked[v] || level[v]==7) continue;
                marked[v]=1;
                patch.push_back(v);
            }
        }
        faces.clear();
        for (auto v : patch) {
            marked[v]=0;
            const auto step=++level[v];
            // First halve the inset twice, then try the unoffset smooth sheet.
            // Only a fold in that sheet needs any of the original relief back.
            if (step==1) ++skin.proxy_relaxed_vertices;
            if (step<3) positions[v]=lerp(positions[v],smooth_positions[v],.5f);
            else if (step==7) {
                positions[v]=mesh.vertices[v];
                ++skin.proxy_raw_fallback_vertices;
            } else positions[v]=lerp(smooth_positions[v],mesh.vertices[v],.25f*(step-3));
            for (int corner=head[v];corner>=0;corner=next[corner]) {
                const auto f=corner/3;
                if (!dirty[f]) { dirty[f]=1; faces.push_back(f); }
            }
        }
        check(faces);
    }
}

Skin inferred_skin(const Topology& source, const Field& field, const Frame& frame, const Bounds& bounds,
        bool closed, unsigned threads) {
    Skin skin;
    const auto& mesh=source.mesh;
    auto& chart=skin.chart.mesh;
    skin.source_to_chart.assign(mesh.triangles.size(),-1);
    chart.vertices=closed ? mesh.vertices : smooth_field(source,mesh.vertices,field.rim,3.f,14,threads);
    if (!closed) {
        const auto smooth_positions=chart.vertices;
        std::vector<float> inset(chart.vertices.size());
        // Retire the source tree before allocating repair scratch or the chart BVH.
        {
            const auto source_bvh=build_sah_bvh(mesh,source.faces,threads);
            parallel_ranges(chart.vertices.size(),threads,8192,[&](auto first, auto last) {
                for (auto v=first; v<last; ++v) {
                    if (field.rim[v]) continue;
                    const auto n=field.smooth_normal[v];
                    float offset=1.6f*smooth(field.edge_distance[v]/4.f)*smooth(field.mouth_distance[v]/3.f);
                    for (auto i=source.vertex_offsets[v];i<source.vertex_offsets[v+1];++i) {
                        const auto j=source.neighbors[i];
                        const float angle=length(n-field.smooth_normal[j]);
                        if (angle>.025f) offset=std::min(offset,.32f*length(mesh.vertices[j]-mesh.vertices[v])/angle);
                    }
                    // Reduce the inset where transverse normals could fold a thin wall.
                    offset*=.25f+.75f*smooth(n.y/.60f);
                    if (offset>.025f && source.vertex_offsets[v]!=source.vertex_offsets[v+1]) {
                        const auto start=mesh.vertices[v]-n*.015f;
                        if (const auto hit=ray_cast(mesh,source_bvh,start,n*-1,offset*2))
                            offset=std::min(offset,.4f*(hit->distance+.015f));
                    }
                    inset[v]=offset;
                }
            });
        }
        // Feather narrow curvature/ray clamps into their one-ring without ever
        // exceeding the local safe inset. Rim depths stay exactly zero.
        parallel_ranges(chart.vertices.size(),threads,8192,[&](auto first,auto last) {
            for (auto v=first;v<last;++v) {
                float depth=inset[v];
                for (auto i=source.vertex_offsets[v];i<source.vertex_offsets[v+1];++i) {
                    const auto j=source.neighbors[i];
                    depth=std::min(depth,inset[j]+.35f*length(smooth_positions[v]-smooth_positions[j]));
                }
                chart.vertices[v]=smooth_positions[v]-field.smooth_normal[v]*depth;
            }
        });
        repair_inset(source,field,smooth_positions,skin,threads);
    } else {
        const float inset=std::min(1.4f,bounds.extent().y*.025f);
        for (auto& p : chart.vertices) p=p+front*inset;
    }
    for (auto f : source.faces) {
        auto tri=mesh.triangles[f];
        const auto normal=unit(face_area_normal(mesh,f))*static_cast<float>(source.sign[f]);
        if (closed && (normal.y>-.28f ||
            (mesh.vertices[tri[0]].y+mesh.vertices[tri[1]].y+mesh.vertices[tri[2]].y)/3 >
                bounds.lo.y+.55f*bounds.extent().y)) continue;
        if ((source.sign[f]<0)!=closed) std::swap(tri[1],tri[2]);
        skin.source_to_chart[f]=static_cast<FaceId>(chart.triangles.size());
        skin.chart_to_source.push_back(f);
        chart.triangles.push_back(tri);
    }
    // Emit only referenced chart rows. UVs and root face indices share this domain.
    std::vector<VertexId> remap(chart.vertices.size(),-1);
    std::vector<Vec3f> compact;
    for (auto& tri : chart.triangles) for (auto& v : tri) {
        if (remap[v]<0) {
            remap[v]=static_cast<VertexId>(compact.size());
            compact.push_back(chart.vertices[v]);
        }
        v=remap[v];
    }
    chart.vertices=std::move(compact);
    finish_chart(skin,frame,bounds,threads);
    return skin;
}

ScalpSurface collision_mesh(const MeshView& view, const Frame& frame, unsigned threads) {
    ScalpSurface collider;
    auto& mesh=collider.mesh;
    for (std::size_t i=0;i<view.world_positions_xyz.size()/3;++i) {
        const auto p=frame.local(xyz(view.world_positions_xyz,i));
        if (!(length(p)<1e8f)) throw SolveError(MTG_INVALID_ARGUMENT,"Facial collider is outside numeric range");
        mesh.vertices.push_back(p);
    }
    for (std::size_t i=0;i<view.triangle_indices.size()/3;++i) {
        const Triangle t{view.triangle_indices[3*i],view.triangle_indices[3*i+1],view.triangle_indices[3*i+2]};
        if (length(cross(mesh.vertices[t[1]]-mesh.vertices[t[0]],mesh.vertices[t[2]]-mesh.vertices[t[0]]))>1e-10f)
            mesh.triangles.push_back(t);
    }
    if (mesh.triangles.empty()) throw SolveError(MTG_INVALID_ARGUMENT,"Facial collider has no usable triangles");
    build_tree(collider,threads);
    return collider;
}

Vec3f barycentric(Vec3f p,Vec3f a,Vec3f b,Vec3f c,Vec3f n) {
    const auto e=b-a, f=c-a, d=p-a;
    const float area=dot(cross(e,f),n);
    if (std::abs(area)<1e-14f) return {};
    const float v=dot(cross(d,f),n)/area, w=dot(cross(e,d),n)/area;
    return {1-v-w,v,w};
}
float component(Vec3f v, int k) { return k==0 ? v.x : k==1 ? v.y : v.z; }
Vec3f clean_bary(Vec3f w) {
    w={std::max(0.f,w.x),std::max(0.f,w.y),std::max(0.f,w.z)};
    return w*(1.f/std::max(1e-20f,w.x+w.y+w.z));
}

// Cross only reciprocal source half-edges. A route approaching a boundary or
// the aperture stops in its current triangle. No 3D snap can reconnect the cut.
SurfaceRef walk(const Topology& t, const Field& field, const Mouth& mouth,
        SurfaceRef current, float remaining, float clearance) {
    const auto& m=t.mesh;
    int came_from=-1;
    Vec3f carried{};
    for (unsigned hop=0; hop<96 && remaining>1e-4f; ++hop) {
        const auto f=current.face;
        const auto tri=m.triangles[f];
        const auto pos=mix(m.vertices,tri,current.barycentric);
        const auto n=unit(face_area_normal(m,f));
        const auto local_dir=unit(tangent(mix(field.direction,tri,current.barycentric),n));
        const auto dir=dot(carried,local_dir)>0 ? unit(lerp(local_dir,carried,.22f),local_dir) : local_dir;
        if (dot(dir,dir)<.5f) break;
        const auto w=barycentric(pos+dir*remaining,m.vertices[tri[0]],m.vertices[tri[1]],m.vertices[tri[2]],n);
        const auto delta=w-current.barycentric;
        int exit=-1; float fraction=1;
        for (int k=0;k<3;++k) {
            const float d=component(delta,k);
            if (d<0 && component(w,k)<-1e-5f) {
                const float r=-component(current.barycentric,k)/d;
                if (r<fraction) { fraction=r; exit=k; }
            }
        }
        const auto end=pos+dir*(remaining*fraction);
        if (mouth_segment(mouth,pos,end,clearance)) break;
        current.barycentric=clean_bary(current.barycentric+delta*fraction);
        if (exit<0) break;
        const auto slot=t.twin[3*f+exit].slot;
        if (slot<0 || slot/3==came_from) break;
        const auto next=m.triangles[slot/3];
        const auto other_n=unit(face_area_normal(m,slot/3));
        // Preserve the along-edge coordinate and rotate the crossing direction
        // from the current oriented tangent plane into the next one.
        const int k=slot%3;
        const auto edge=unit(m.vertices[next[(k+1)%3]]-m.vertices[next[(k+2)%3]]);
        const auto a=cross(n*float(t.sign[f]),edge), b=cross(other_n*float(t.sign[slot/3]),edge);
        carried=unit(edge*dot(dir,edge)+b*dot(dir,a));
        current={slot/3,clean_bary(barycentric(end,m.vertices[next[0]],m.vertices[next[1]],m.vertices[next[2]],other_n))};
        came_from=f;
        remaining*=1-fraction;
    }
    return current;
}

struct Preset {
    unsigned guide_count, render_count, controls;
    float length, radius, launch, lip;
};
constexpr std::array presets{
    Preset{850,32000,9,13,.081f,28,1.f},
    Preset{600,38000,5,3.7f,.074f,47,.72f},
    Preset{850,32000,9,13,.081f,28,1.f},
    Preset{950,34000,11,29,.088f,32,1.25f},
    Preset{1050,34000,15,67,.091f,37,1.55f}
};

uint32_t hash(uint32_t x) {
    x^=x>>16; x*=0x7feb352du; x^=x>>15; x*=0x846ca68bu; return x^(x>>16);
}
float random(uint32_t key, uint32_t stream) { return float(hash(key+0x9e3779b9u*stream)>>8)*0x1p-24f; }

struct Cell {
    int x,y,z;
    bool operator==(const Cell&) const = default;
};
struct CellHash {
    std::size_t operator()(Cell c) const {
        return hash(uint32_t(c.x)*0x9e3779b9u ^ uint32_t(c.y)*0x85ebca6bu ^ uint32_t(c.z)*0xc2b2ae35u);
    }
};
Cell cell(Vec3f p, float inv) { return {int(std::floor(p.x*inv)),int(std::floor(p.y*inv)),int(std::floor(p.z*inv))}; }

struct Domain {
    const MeshView& input;
    const Topology& source;
    const Field& field;
    const Mouth& mouth;
    const Skin& skin;
    const ScalpSurface* collider;
    const TriangleBvh* sculpt_tree;
    const Bounds& bounds;
    const Frame& frame;
    const MtgFacialGroomConfig& options;
    const Preset& preset;
    bool closed;
    float mouth_clearance;
    float radius;
};

struct SampleArea {
    std::vector<FaceId> ids;
    std::vector<double> cdf;
    double area{};
};

// Continuous 3-D value noise in canonical space: no UV seams or dependence
// on face numbering. Different octaves break up both islands and their edges.
float patch_noise(Vec3f p, uint32_t seed) {
    const auto c=cell(p,1);
    const float x=smooth(p.x-c.x), y=smooth(p.y-c.y), z=smooth(p.z-c.z);
    const auto line=[&](int j,int k) {
        const auto value=[&](int i) {
            return random(seed^uint32_t(CellHash{}({c.x+i,c.y+j,c.z+k})),31);
        };
        return std::lerp(value(0),value(1),x);
    };
    return std::lerp(std::lerp(line(0,0),line(1,0),y),std::lerp(line(0,1),line(1,1),y),z);
}

struct RootMask {
    float proximal, feather, lip, freedom, prominence;
};

RootMask root_mask(const Domain& d, SurfaceRef ref) {
    const auto tri=d.source.mesh.triangles[ref.face];
    const auto w=ref.barycentric;
    const float lip=mix(d.field.mustache,tri,w);
    const float freedom=d.mouth.active() ? smooth((mix(d.field.mouth_distance,tri,w)-3.5f)/5.5f) :
        1-smooth((lip-.25f)/.50f);
    const float prominence=d.options.preset==MTG_FACIAL_PRESET_STUBBLE ? 0.f :
        mix(d.field.prominence,tri,w)*freedom;
    const float flow=smooth((mix(d.field.inflow,tri,w)-.04f)/.48f);
    if (flow==0 || d.options.edge_feather==0) return {0,1,lip,freedom,prominence};
    const float band=std::clamp(d.bounds.extent().x*.125f,7.f,20.f);
    const float edge=mix(d.field.edge_distance,tri,w);
    const auto p=mix(d.source.mesh.vertices,tri,w);
    const auto seed=d.options.seed;
    const float noise=.56f*patch_noise(p*(1/11.f),seed)+.30f*patch_noise(p*(1/4.7f),seed+1)+
                      .14f*patch_noise(p*(1/2.1f),seed+2);
    const float patch=2*smooth((noise-.29f)/.42f)-1;
    // Only inflowing borders can recede. Extend pockets into the thinner
    // interior, but leave the outflow hem and the lip's supporting roots solid.
    const float rim=1-smooth(edge/band+.18f*patch);
    const float pockets=.38f*std::max(0.f,-patch)*(1-smooth(edge/(1.55f*band)));
    const float loss=flow*clamp01(rim+pockets)*freedom;
    return {smooth(d.options.edge_feather/.75f)*loss,
            1-d.options.edge_feather*loss*(1-.72f*lip),lip,freedom,prominence};
}

SampleArea sample_area(const Domain& d) {
    SampleArea a;
    const bool on_chart=d.closed && !d.skin.authored;
    const auto& mesh=on_chart ? d.skin.chart.mesh : d.source.mesh;
    const auto count=on_chart ? mesh.triangles.size() : d.source.faces.size();
    for (std::size_t i=0;i<count;++i) {
        const auto f=on_chart ? static_cast<FaceId>(i) : d.source.faces[i];
        const auto n=face_area_normal(mesh,f);
        if (d.closed && !on_chart && n.y*d.source.sign[f]<0) continue;
        const FaceId source_face=on_chart ? d.skin.chart_to_source[f] : f;
        const SurfaceRef center{source_face,{1.f/3,1.f/3,1.f/3}};
        const auto mask=root_mask(d,center);
        const float weight=std::lerp(on_chart ? 1.f : .22f+.78f*mask.feather,.035f,mask.proximal);
        const float area=length(n)*.5f;
        if (!(area>0)) continue;
        a.area+=area*weight;
        a.ids.push_back(f); a.cdf.push_back(a.area);
    }
    return a;
}

struct Follicle {
    ScalpPin pin;
    SurfaceRef source;
    Vec3f root, normal, tangent, sculpt_normal;
    RootMask mask;
    float relief{}, envelope{}, spacing{}, packing{};
    int parent{-1};
    uint32_t key{};
};

std::optional<Follicle> follicle(const Domain& d, const SampleArea& a, uint32_t key) {
    const auto select=std::upper_bound(a.cdf.begin(),a.cdf.end(),random(key,1)*a.area)-a.cdf.begin();
    if (static_cast<std::size_t>(select)>=a.ids.size()) return {};
    const auto f=a.ids[select];
    const float r=std::sqrt(random(key,2)), s=random(key,3);
    const Vec3f w{1-r,r*(1-s),r*s};
    const auto& base=d.skin.chart;
    const auto& sculpt=d.source.mesh;
    Follicle out{};
    out.key=key;
    if (d.closed && !d.skin.authored) {
        out.pin={f,w,scalp_pin_uv(base,f,w)};
        out.root=scalp_pin_position(base,out.pin);
        const auto from=Vec3f{out.root.x,d.bounds.hi.y+1,out.root.z};
        const auto hit=ray_cast(sculpt,*d.sculpt_tree,from,front*-1,d.bounds.extent().y+2);
        if (!hit || hit->position.y-out.root.y<.45f) return {};
        out.source=hit->ref;
        out.relief=hit->position.y-out.root.y;
    } else {
        out.source={f,w};
        const auto p=mix(sculpt.vertices,sculpt.triangles[f],w);
        const auto n=unit(mix(d.field.smooth_normal,sculpt.triangles[f],w),front);
        if (d.skin.authored) {
            const float reach=std::clamp(d.bounds.extent().y*.70f,8.f,125.f);
            const auto hit=project_explicit_scalp(base,p,reach,{-1,n,.22f,.35f,false});
            if (!hit) return {};
            out.pin=hit->pin; out.root=hit->position;
            out.relief=std::max(0.f,hit->signed_side);
        } else {
            const auto g=d.skin.source_to_chart[f];
            const auto b=d.source.sign[f]<0 ? Vec3f{w.x,w.z,w.y}:w;
            out.pin={g,b,scalp_pin_uv(base,g,b)};
            out.root=scalp_pin_position(base,out.pin);
            out.relief=std::max(0.f,dot(p-out.root,n));
        }
    }
    if (in_mouth(d.mouth,out.root,d.mouth_clearance) ||
        in_mouth(d.mouth,mix(sculpt.vertices,sculpt.triangles[out.source.face],out.source.barycentric),d.mouth_clearance)) return {};
    const auto tri=sculpt.triangles[out.source.face];
    out.normal=unit(face_area_normal(base.mesh,out.pin.triangle),front);
    const auto aim=mix(d.field.direction,tri,out.source.barycentric);
    out.tangent=unit(tangent(aim,out.normal),unit(tangent(up*-1,out.normal)));
    if (dot(out.tangent,out.tangent)<.5f) return {};
    // Keep the unsmoothed face normal for compatibility: the inset chart
    // can round a sharp crease away, especially at a shared edge.
    out.sculpt_normal=unit(face_area_normal(sculpt,out.source.face)*float(d.source.sign[out.source.face]),out.normal);
    const float boundary_distance=mix(d.field.edge_distance,tri,out.source.barycentric);
    out.envelope=out.relief+(!d.closed && !d.skin.authored ? .18f*boundary_distance : 0.f);
    out.mask=root_mask(d,out.source);
    if (d.closed) out.mask.feather*=.36f+.64f*smooth(out.relief/std::max(2.f,d.bounds.extent().y*.18f));
    return out;
}

std::vector<Follicle> distribute(const Domain& d, const SampleArea& a, unsigned target,
        uint32_t seed, std::span<const Follicle> occupied = {}) {
    std::vector<Follicle> result;
    if (!target || a.ids.empty()) return result;
    const float spacing=std::max(.035f,std::sqrt(float(a.area)/(target+occupied.size()))*.73f);
    const float inverse=1/(spacing*1.4f);
    // Area sampling is parallel. Accept in seed order for replayable variable-radius blue noise.
    std::unordered_map<Cell,std::vector<unsigned>,CellHash> grid;
    grid.reserve(target+occupied.size());
    for (unsigned i=0;i<occupied.size();++i) grid[cell(occupied[i].root,inverse)].push_back(i);
    result.reserve(target);
    constexpr unsigned block=2048;
    std::vector<std::optional<Follicle>> candidates(block);
    const unsigned limit=target*9+block;
    for (unsigned i=0; i<limit && result.size()<target; i+=block) {
        const auto n=std::min(block,limit-i);
        parallel_ranges(n,d.options.thread_count,256,[&](auto first,auto last) {
            for (auto k=first;k<last;++k) candidates[k]=follicle(d,a,hash(seed+i+static_cast<uint32_t>(k)));
        });
        for (unsigned k=0;k<n && result.size()<target;++k) {
            if (!candidates[k]) continue;
            auto p=*candidates[k];
            // Evaluate at the actual sculpt hit, including the front wall of a
            // closed volume. Rejection alone would refill grooves at high budgets.
            const float valley=std::max(0.f,-p.mask.prominence);
            if (random(p.key,17)>std::lerp(1.f,.012f,std::pow(p.mask.proximal,.80f))*(1-.38f*valley)) continue;
            p.spacing=spacing*(.83f+.57f*(1-p.mask.feather)+1.15f*p.mask.proximal+.29f*valley);
            const auto c=cell(p.root,inverse);
            bool accept=true;
            for (int z=-1;z<=1 && accept;++z) for (int y=-1;y<=1 && accept;++y)
                for (int x=-1;x<=1 && accept;++x) {
                    const auto it=grid.find({c.x+x,c.y+y,c.z+z});
                    if (it==grid.end()) continue;
                    for (const auto index : it->second) {
                        const bool guide=index<occupied.size();
                        const auto& old=guide ? occupied[index] : result[index-occupied.size()];
                        const auto delta=old.root-p.root;
                        const float dist=guide ? p.spacing*.75f : (p.spacing+old.spacing)*.5f;
                        if (dot(delta,delta)<dist*dist) { accept=false; break; }
                    }
                }
            if (accept) {
                grid[c].push_back(static_cast<unsigned>(occupied.size()+result.size()));
                result.push_back(p);
            }
        }
    }
    // Reuse the blue-noise grid. A compact kernel one cell wide counts nearby
    // roots on this sheet, not rejected darts, hidden guides or the far wall.
    const auto& cells=grid;
    parallel_ranges(result.size(),d.options.thread_count,256,[&](auto first,auto last) {
        for (auto i=first;i<last;++i) {
            auto& p=result[i];
            const auto c=cell(p.root,inverse);
            float density=0;
            for (int z=-1;z<=1;++z) for (int y=-1;y<=1;++y) for (int x=-1;x<=1;++x) {
                const auto it=cells.find({c.x+x,c.y+y,c.z+z});
                if (it==cells.end()) continue;
                for (const auto index : it->second) {
                    if (index<occupied.size() || index==occupied.size()+i) continue;
                    const auto& q=result[index-occupied.size()];
                    if (d.source.component[p.source.face]!=d.source.component[q.source.face]) continue;
                    const auto delta=(q.root-p.root)*inverse;
                    density+=std::max(0.f,1-dot(delta,delta))*clamp01(dot(p.normal,q.normal));
                }
            }
            p.packing=1-std::exp(-density);
        }
    });
    return result;
}

class GuideIndex {
public:
    GuideIndex(const Domain& d, const std::vector<Follicle>& guides, float spacing)
        : d_(d), guides_(guides), inverse_(1/spacing) {}
    void insert(int i) { grid_[cell(guides_[i].root,inverse_)].push_back(i); }
    int find(const Follicle& fiber, float reach=inf) const {
        const auto center=cell(fiber.root,inverse_);
        int best=-1;
        float distance=reach*reach;
        for (int ring=0;ring<=3;++ring) {
            for (int z=-ring;z<=ring;++z) for (int y=-ring;y<=ring;++y) for (int x=-ring;x<=ring;++x) {
                if (std::max({std::abs(x),std::abs(y),std::abs(z)})!=ring) continue;
                const auto it=grid_.find({center.x+x,center.y+y,center.z+z});
                if (it==grid_.end()) continue;
                for (const auto i : it->second) {
                    const auto& g=guides_[i];
                    const auto delta=g.root-fiber.root;
                    const auto ds=dot(delta,delta);
                    if (ds>=distance || !compatible(fiber,g)) continue;
                    // A close sub-tuft must not smuggle a fiber across a fold
                    // or the aperture to an incompatible macro spine.
                    if (g.parent!=i && !compatible(fiber,guides_[g.parent])) continue;
                    distance=ds; best=i;
                }
            }
            if (distance<=float(ring*ring)/(inverse_*inverse_)) break;
        }
        return best;
    }
private:
    bool compatible(const Follicle& a, const Follicle& b) const {
        const auto& mouth=d_.mouth;
        if (d_.source.component[a.source.face]!=d_.source.component[b.source.face] ||
            (a.root.x<mouth.center_x)!=(b.root.x<mouth.center_x) ||
            dot(a.normal,b.normal)<.58f || dot(a.sculpt_normal,b.sculpt_normal)<.48f ||
            dot(a.tangent,b.tangent)<.12f) return false;
        const auto delta=a.root-b.root;
        const float transverse=dot(delta,a.normal+b.normal);
        return transverse*transverse<2.25f*dot(delta,delta) &&
            !mouth_segment(mouth,a.root,b.root,d_.mouth_clearance);
    }
    const Domain& d_;
    const std::vector<Follicle>& guides_;
    float inverse_;
    std::unordered_map<Cell,std::vector<int>,CellHash> grid_;
};

using Bezier = std::array<Vec3f,4>;
using Weights = std::array<float,4>;

// Convert each endpoint-clamped cubic span to Bezier coefficients once. de
// Boor samples at 0, 1/3, 2/3, 1 determine the cubic exactly.
std::vector<std::array<Weights,4>> bezier_weights(unsigned controls) {
    constexpr unsigned degree=3;
    const unsigned spans=controls-degree;
    std::vector<std::array<Weights,4>> weights(spans);
    const auto knot=[&](unsigned k) { return float(k<=degree ? 0 : std::min(k-degree,spans)); };
    for (unsigned span=0;span<spans;++span) {
        const unsigned k=span+degree;
        for (unsigned sample=0;sample<4;++sample) {
            const float t=span+sample/3.f;
            std::array<Weights,4> work{};
            for (unsigned j=0;j<4;++j) work[j][j]=1;
            for (unsigned r=1;r<=degree;++r) for (unsigned j=degree;j>=r;--j) {
                const unsigned i=k-degree+j;
                const float alpha=(t-knot(i))/(knot(i+degree-r+1)-knot(i));
                for (unsigned q=0;q<4;++q) work[j][q]=std::lerp(work[j-1][q],work[j][q],alpha);
            }
            weights[span][sample]=work[3];
        }
        const auto samples=weights[span];
        for (unsigned j=0;j<4;++j) {
            weights[span][1][j]=(18*samples[1][j]-9*samples[2][j]-5*samples[0][j]+2*samples[3][j])/6;
            weights[span][2][j]=(18*samples[2][j]-9*samples[1][j]-5*samples[3][j]+2*samples[0][j])/6;
        }
    }
    return weights;
}

std::pair<Bezier,Bezier> split(const Bezier& curve) {
    const auto a=lerp(curve[0],curve[1],.5f), b=lerp(curve[1],curve[2],.5f), c=lerp(curve[2],curve[3],.5f);
    const auto d=lerp(a,b,.5f), e=lerp(b,c,.5f), mid=lerp(d,e,.5f);
    return {{curve[0],a,d,mid},{mid,e,c,curve[3]}};
}

bool clear_curve(const Domain& d, const Bezier& curve, Vec3f launch_normal, unsigned depth, bool root_span) {
    const auto a=curve[0], b=curve[3];
    const float deviation=std::sqrt(std::max(segment_distance_sq(curve[1],a,b),segment_distance_sq(curve[2],a,b)));
    // The Bezier convex hull is inside this capsule. Expand the mouth prism by
    // the same bound so even an evaluated span with safe controls cannot bridge it.
    if (in_mouth(d.mouth,a,d.mouth_clearance) || in_mouth(d.mouth,b,d.mouth_clearance)) return false;
    const bool mouth_clear=!mouth_segment(d.mouth,a,b,d.mouth_clearance+deviation);
    // The pin is a deliberate contact. Check a short, outward, centerline-only
    // prefix at the pin and certify the remainder against both sheets.
    if (root_span && length(b-a)<.035f && deviation<.001f) {
        const auto out=unit(b-a);
        if (!mouth_clear || dot(out,launch_normal)<=.02f) return false;
        const auto start=a+(b-a)*.04f;
        return !explicit_scalp_sheet_intersects(d.skin.chart,start,b,deviation) &&
               (!d.collider || !explicit_scalp_sheet_intersects(*d.collider,start,b,deviation));
    }
    if (!root_span && mouth_clear) {
        const float padding=deviation+.0004f;
        if (!explicit_scalp_sheet_intersects(d.skin.chart,a,b,padding) &&
            (!d.collider || !explicit_scalp_sheet_intersects(*d.collider,a,b,padding))) return true;
    }
    if (depth>=11) return false;
    const auto [left,right]=split(curve);
    return clear_curve(d,left,launch_normal,depth+1,root_span) && clear_curve(d,right,launch_normal,depth+1,false);
}

struct Strand {
    std::array<Vec3f,max_points> control;
    std::array<LinearRgb,max_points> color;
    float length{}, control_length{}, curl_span{}, depth{}, radius{}, tip_ratio{}, packing{}, crevice{};
    int layer{}, guide{};
    bool feather_tip{}, deflected{};
};

std::array<float,max_points> control_distances(const Strand& strand, unsigned count) {
    std::array<float,max_points> arc{};
    for (unsigned i=1;i<count;++i) arc[i]=arc[i-1]+length(strand.control[i]-strand.control[i-1]);
    return arc;
}

struct LockGuide {
    const Follicle& follicle;
    const Strand& curve;
};

// Soft length knees in canonical mm. The lip band follows the detected mouth,
// not the height of the whole sculpt (which can include a very long chin).
float regional_length(const Domain& d, Vec3f p, float region, float target, float style) {
    if (style==0 || target<=10.f) return target;
    float cheek=smooth((region-.36f)/.51f), lip=0;
    if (d.mouth.active()) {
        const float dz=p.z-d.mouth.center_z;
        const float width=std::max(1.f,d.mouth.half_width);
        cheek=smooth((dz/width+1.15f)/1.55f);
        lip=smooth(dz/std::max(1.f,.32f*d.mouth.box.extent().z))*
            (1-smooth((std::abs(p.x-d.mouth.center_x)/width-.73f)/.68f));
    }
    const float extra=target-10.f, knee=std::lerp(32.f,10.f,lip);
    return std::lerp(target,10.f+extra*knee/(extra+knee),style*std::max(cheek,lip));
}

// Gravity turns successive increments rather than adding a second length to
// the tip. Above the aperture the fall turns sideways until clear of the lip.
Vec3f fall_direction(const Mouth& mouth, Vec3f p, float clearance) {
    if (!mouth.active() || p.z<=mouth.center_z || p.z>mouth.box.hi.z+12.f) return up*-1;
    const float dx=p.x-mouth.center_x;
    const float corner=std::abs(dx)-mouth.half_width-clearance;
    const float around=(1-smooth((corner+3.f)/7.f))*(1-smooth((p.z-mouth.box.hi.z)/12.f));
    return unit({dx<0 ? -around : around,0,-1+.91f*around});
}

// Parallel transport the bend plane along the uncurled walk. Rebuilding it
// from a global up vector would twist a lock as it turns off the jaw.
struct BendFrame {
    Vec3f axis, side, normal;
    void advance(Vec3f step) {
        const auto next=unit(step,axis);
        const float denom=1+dot(axis,next);
        if (denom>1e-5f) side=side-(axis+next)*(dot(side,next)/denom);
        side=unit(tangent(side,next),unit(cross(normal,next),side));
        axis=next;
        normal=cross(axis,side);
    }
};

// Match fractions of the two curled control arcs, not control indices or the
// uncurled surface walk. Project out the axial error: stagger is not a defect.
void gather_lock(Strand& strand, const LockGuide& lock, unsigned count, float strength,
                 float limit, float normal_gain, float hang, float mid_gain=.22f) {
    const auto& guide=lock.curve;
    const auto arc=control_distances(strand,count);
    const float total=arc[count-1];
    if (total<1e-5f) return;
    // A guide shortened by a collision retry cannot steer a much longer tail.
    const float match=std::min(total,guide.control_length)/std::max(total,guide.control_length);
    strength*=smooth((match-.25f)/.32f);
    unsigned segment=1;
    float start=0;
    for (unsigned j=2;j<count;++j) {
        const float u=arc[j]/total, station=u*guide.control_length;
        for (;;) {
            const auto a=guide.control[segment-1], delta=guide.control[segment]-a;
            const float span=length(delta);
            if (start+span>=station || segment+1==count) {
                const float t=clamp01((station-start)/std::max(span,1e-6f));
                const auto before=segment>1 ? a-guide.control[segment-2] : delta;
                const auto after=segment+1<count ? guide.control[segment+1]-guide.control[segment] : delta;
                const auto axis=unit(delta+lerp(before,after,t),unit(delta));
                const float distal=smooth((u-.45f)/.55f);
                // Gravity biases only released tips. Keep a real cross-section
                // even there, with less radial pull across measured sculpt depth.
                const auto along=unit(lerp(axis,up*-1,.68f*hang*distal),axis);
                const auto radial=unit(tangent(lock.follicle.normal,along));
                auto pull=tangent(a+delta*t-strand.control[j],along);
                pull=pull-radial*((1-normal_gain)*dot(pull,radial));
                const float ramp=mid_gain*smooth((u-.12f)/.33f)+(1-mid_gain)*distal;
                const float bound=limit/std::sqrt(limit*limit+dot(pull,pull));
                strand.control[j]=strand.control[j]+pull*(strength*ramp*bound);
                break;
            }
            start+=span;
            ++segment;
        }
    }
}

// A failed span is a steering hint, never a clearance waiver. Slide the suffix
// toward the incoming side of the obstruction, preserving both launch controls.
// A small correction is sufficient for glancing contacts; substantial collisions
// still need the shorter re-walk below.
bool deflect_tip(const Domain& d, const Follicle& root, const Bezier& b, unsigned span,
                 std::span<Vec3f> controls, float step) {
    const auto a=b[0], chord=b[3]-a;
    const float deviation=std::sqrt(std::max(segment_distance_sq(b[1],a,b[3]),segment_distance_sq(b[2],a,b[3])));
    Vec3f away=root.normal, contact=a, slide{};
    bool on_collider=false;
    if (mouth_segment(d.mouth,a,b[3],d.mouth_clearance+deviation)) {
        // Forward displacement cannot escape the extruded mouth prism.
        float closest=inf;
        const auto& rim=d.mouth.rim;
        for (std::size_t i=0;i<rim.size();++i) {
            auto v=a-rim[i], edge=rim[(i+1)%rim.size()]-rim[i];
            v.y=edge.y=0;
            const auto delta=v-edge*clamp01(dot(v,edge)/std::max(1e-20f,dot(edge,edge)));
            const float ds=dot(delta,delta);
            if (ds<closest) { closest=ds; away=delta; }
        }
        away=unit(away,up);
    } else {
        const auto dir=unit(chord);
        float reach=length(chord);
        const auto avoid=[&](const ScalpSurface& surface, FaceId ignore, bool coat) {
            if (const auto hit=ray_cast(surface.mesh,surface.bvh,a,dir,reach,ignore)) {
                reach=hit->distance;
                away=dot(hit->normal,dir)>0 ? hit->normal*-1 : hit->normal;
                if (coat) {
                    // Bend along the contacted plane rather than flattening a
                    // long suffix against a horizontal shoulder or coat lapel.
                    on_collider=true;
                    contact=hit->position;
                    const auto along=tangent(dir,away);
                    slide=unit(along+tangent(front,away)*(.35f*(1-length(along))))*
                        (.6f*std::abs(dot(dir,away)));
                }
            }
        };
        avoid(d.skin.chart,span==0 ? root.pin.triangle : invalid_id,false);
        if (d.collider) avoid(*d.collider,invalid_id,true);
    }
    const float margin=std::clamp(.24f*step,.18f,.9f);
    bool moved=false;
    for (unsigned j=std::max(2u,span+1);j<controls.size();++j) {
        const float limit=on_collider ? std::min(18.f,1.12f*step*(j-span)) : std::min(4.f,.65f*step*(j-span));
        const float push=std::clamp(margin-dot(controls[j]-contact,away),0.f,limit);
        if (push>0) {
            controls[j]=d.frame.local(d.frame.world(controls[j]+(away+slide)*push));
            moved=true;
        }
    }
    return moved;
}

std::optional<Strand> grow(const Domain& d, const Follicle& root,
        std::span<const std::array<Weights,4>> weights, std::optional<LockGuide> macro = std::nullopt,
        std::optional<LockGuide> guide = std::nullopt) {
    const unsigned samples=static_cast<unsigned>(weights.size()+3);
    const auto& m=d.source.mesh;
    const auto seed=root.key;
    const auto lock_seed=guide ? guide->follicle.key : seed;
    const auto& anchor=macro ? macro->follicle : root;
    const float family=random(seed,8);
    const bool stubble=d.options.preset==MTG_FACIAL_PRESET_STUBBLE;
    const bool long_beard=d.options.preset==MTG_FACIAL_PRESET_LONG_BEARD;
    const float wiriness=clamp01(1.6f*d.options.frizz_strength+1.1f*d.options.curl_strength);
    const float halo_share=stubble ? .012f : .012f+.068f*wiriness;
    // Preserve the relative mix of the three structural layers as wires are
    // added. Every spine traces a full body lock, regardless of coat sampling.
    const float coat=(1-halo_share)/.988f;
    const int layer=!guide ? MTG_LAYER_BODY : family<.27f*coat ? MTG_LAYER_UNDERCOAT :
                    family<.83f*coat ? MTG_LAYER_BODY : family<1-halo_share ? MTG_LAYER_CANOPY : MTG_LAYER_HALO;
    const bool tuft=layer==MTG_LAYER_BODY || layer==MTG_LAYER_CANOPY;
    const bool wire=layer==MTG_LAYER_HALO && !stubble;
    constexpr std::array layer_length{.58f,1.f,1.28f,1.47f};
    constexpr std::array layer_loft{.19f,.59f,.88f,1.02f};
    constexpr std::array layer_depth{.12f,.47f,.78f,.94f};
    const auto source_origin=mix(m.vertices,m.triangles[root.source.face],root.source.barycentric);
    const float region=clamp01((source_origin.z-d.bounds.lo.z)/std::max(.01f,d.bounds.extent().z));
    const float jaw=1-smooth(region/.43f);
    const float nominal=d.preset.length*fallback(d.options.length_scale,1);
    // Leave the short presets' relief tracing intact. Scale overrides can move
    // any style continuously into (or out of) the long, flexible regime.
    const float style=smooth((nominal-13.f)/16.f);
    const float coarse=(stubble ? 0.f :
        d.options.preset==MTG_FACIAL_PRESET_SHORT_BEARD ? .38f :
        d.options.preset==MTG_FACIAL_PRESET_FULL_BEARD ? 1.f : .08f);
    const float thickness=smooth(root.envelope/8.f);
    const float proximal_length=1-.78f*root.mask.proximal*(1-root.mask.feather);
    const float local_length=std::lerp(.82f,1.12f,thickness);
    const float lip=root.mask.lip;
    const float freedom=stubble ? 0.f : smooth((nominal-4.f)/8.f)*root.mask.freedom*
        (1-.80f*lip)*(1-.78f*root.mask.proximal);
    const float wild=freedom*clamp01(1.1f*d.options.clump_strength+.54f*wiriness)*(long_beard?.55f:1.f);
    const float stagger=wild*(.21f+.18f*jaw)*(2*smooth(random(anchor.key,21))-1);
    const float crest=std::max(0.f,root.mask.prominence), valley=std::max(0.f,-root.mask.prominence);
    const auto root_delta=guide ? guide->follicle.root-root.root : Vec3f{};
    const float separation=length(root_delta);
    const float affinity=guide ? (1-smooth((separation-4.f)/6.f))*
        smooth(dot(root.normal,guide->follicle.normal))*
        smooth((dot(root.tangent,guide->follicle.tangent)+.1f)/.8f) : 1.f;
    const float loose=1-d.options.clump_strength;
    const float gather=1-loose*loose*loose;
    const float cohesion=gather*affinity*smooth((nominal-4.f)/12.f)*
        (1-.75f*lip)*(1-.70f*root.mask.proximal);
    const float share=tuft ? cohesion : 0.f;
    const auto trait=[&](unsigned stream) {
        return std::lerp(random(seed,stream),random(lock_seed,stream),share);
    };
    // Preserve the canopy above each staggered body, including closed lofts.
    const float extension=wire ? 1.13f+.09f*jaw : layer_length[layer]*(1+.26f*jaw*float(layer>=MTG_LAYER_CANOPY));
    const float scale=layer==MTG_LAYER_CANOPY && !d.closed && !long_beard ?
        std::lerp(extension,1.f,.58f*share*coarse) : extension;
    const float target=nominal*scale*(.80f+.40f*trait(9))*(.37f+.63f*root.mask.feather)*
        proximal_length*local_length*(1+stagger)*(1+.18f*crest-.30f*valley);
    const float strand_length=regional_length(d,source_origin,region,target,style);
    const float drape=style*smooth((strand_length-10.f)/11.f);
    const float radius=d.radius*(.66f+.51f*random(seed,10))*(.55f+.45f*root.mask.feather);
    const float angle=fallback(d.options.launch_angle_deg,d.preset.launch)*std::numbers::pi_v<float>/180;
    const auto launch=unit(root.tangent*std::cos(angle)+root.normal*std::sin(angle));
    auto lateral=unit(cross(root.normal,root.tangent));
    if (guide && share>0) {
        const auto side=cross(guide->follicle.normal,guide->follicle.tangent);
        lateral=unit(tangent(lerp(lateral,side,share),root.tangent),lateral);
    }
    const auto clump_delta=tangent(root_delta,root.normal);
    const float base_pull=tuft ? 1-share : layer==MTG_LAYER_UNDERCOAT ? .45f : 0.f;
    const auto root_clump=unit(clump_delta)*std::min(length(clump_delta)*.38f,strand_length*.16f)*
        (d.options.clump_strength*affinity*base_pull);
    constexpr float turn=2*std::numbers::pi_v<float>;
    const float frequency=trait(11);
    const float wave=turn*std::lerp(.38f+frequency*.5f,.72f+frequency*.82f,coarse);
    const float lock_phase=random(lock_seed,12);
    const float phase=turn*(lock_phase+(1-share)*std::remainder(random(seed,12)-lock_phase,1.f));
    const float lock_wave=turn*(.87f+.43f*trait(14));
    const float curl_span=strand_length*(.10f+.14f*jaw)*(1+.12f*coarse);
    const float frizz_scale=d.options.frizz_strength*(1-.90f*share)*
        (layer==MTG_LAYER_HALO ? .42f : layer==MTG_LAYER_CANOPY ? .26f : .11f);
    const float frizz_phase=turn*random(seed,19);
    // Stagger can cut into the hem but cannot extend the local release
    // budget. Bound sideways styling as well on thin, authored shells.
    const float trim=std::clamp(2.5f+.75f*root.envelope,3.5f,12.f);
    const bool free_jaw=d.options.preset==MTG_FACIAL_PRESET_FULL_BEARD && !d.skin.authored && !d.closed;
    const float overhang=free_jaw ? std::clamp(19.f+.65f*root.envelope,19.f,25.f) : trim;
    const float free_tip_limit=long_beard ? inf : overhang*(1+std::min(0.f,stagger));
    const float styling_limit=d.skin.authored && !d.closed && !long_beard ? trim : 11.f;
    // One signed sweep and late outward hook per parent, in the transported
    // frame. Keep long tails flowing and the supporting undercoat recessed.
    const float sweep_span=std::min({9.f,styling_limit,.35f*strand_length})*wild*(.58f+.42f*jaw)*
        (layer==MTG_LAYER_UNDERCOAT ? .25f : 1.f);
    const float splay=sweep_span*(2*smooth(random(anchor.key,22))-1);
    const float hook_span=sweep_span*(.13f+.43f*random(anchor.key,23)+.32f*crest);
    // A wire has a single arch, not the tuft's multi-turn curl plus frizz.
    float wire_side=0, wire_lift=0;
    if (wire) {
        const float span=freedom*wiriness*std::min({styling_limit,.68f*strand_length,4.f+7.f*random(seed,24)});
        const float wire_angle=std::copysign(.32f+.72f*random(seed,25),random(seed,26)-.5f);
        wire_side=span*std::sin(wire_angle);
        wire_lift=span*std::cos(wire_angle);
    }
    // Only the added loft saturates. An authored gap or the measured depth of
    // a closed beard is real volume, not puff, and must not be flattened.
    const float excess=std::max(0.f,strand_length-13.f);
    const float loft_length=std::lerp(strand_length,std::min(strand_length,13.f)+13.f*excess/(13.f+excess),drape);
    const float envelope=d.closed ? root.relief*layer_loft[layer]*(.79f+.29f*trait(13)) :
        root.relief*layer_loft[layer]+(.46f+2.5f*layer_loft[layer])*std::sqrt(loft_length/11.f);
    const float loft_gain=1+(.24f*crest-.25f*valley)*(d.closed?.45f:1.f);
    const float lift=std::clamp(envelope*loft_gain,.14f,std::max(.14f,strand_length*(d.closed?1.22f:.49f)));
    const float projected_length=std::sqrt(std::max(strand_length*strand_length-lift*lift,.18f*strand_length*strand_length));
    Strand strand{};
    strand.guide=guide ? guide->curve.guide : 0;
    strand.radius=wire ? std::min(1.12f*radius,1.17f*d.radius) : radius;
    strand.tip_ratio=stubble ? .54f : layer==MTG_LAYER_HALO ? .14f : .19f;
    strand.curl_span=guide ? std::lerp(curl_span,std::min(guide->curve.curl_span,1.15f*curl_span),share) : curl_span;
    strand.depth=layer_depth[layer];
    const float core=guide ? affinity*(1-smooth(separation/(1.65f*guide->follicle.spacing))) : 1.f;
    strand.packing=.60f*root.packing+.40f*core;
    strand.layer=layer;
    strand.feather_tip=layer>=MTG_LAYER_CANOPY || root.mask.feather<.68f;
    strand.color[0]=sample_base_color(d.input,root.source,{.026f,.020f,.015f});
    // The last long-beard rescue reaches the same local scale as a full
    // beard's shortest re-walk, even when the obstruction is near the pin.
    for (float retry : {1.f,.66f,.39f,.18f}) {
        if (retry<.39f && (nominal<=32.f || strand_length<20.f)) break;
        auto ref=root.source;
        auto station=source_origin;
        auto tangency=root.tangent;
        float release=0, raw_release=0;
        bool free_tip=false;
        Vec3f previous{}, bend{}, center=root.root, loft_normal=root.normal;
        BendFrame frame{root.tangent,lateral,cross(root.tangent,lateral)};
        strand.control[0]=root.root;
        const float step=projected_length*retry/(samples-1);
        const float handle=std::max(.028f,std::min(step*.65f,strand_length*.21f*retry));
        strand.control[1]=root.root+launch*std::lerp(handle,std::min(handle,1.35f),drape);
        // A shorter rescue route still needs stand-off from the skin.
        const float depth_scale=std::lerp(retry,std::sqrt(retry),drape);
        for (unsigned j=1;j<samples;++j) {
            const auto next=free_tip ? ref : walk(d.source,d.field,d.mouth,ref,step,d.mouth_clearance);
            const auto tri=m.triangles[next.face];
            const auto p=mix(m.vertices,tri,next.barycentric);
            if (length(p-station)<step*.22f) {
                raw_release+=step*.68f;
                release=std::isfinite(free_tip_limit) ?
                    free_tip_limit*(1-std::exp(-raw_release/free_tip_limit)) : raw_release;
                // Once off the jaw, do not keep trying to attach a hanging tip
                // to the same edge (or to the other side of a cut).
                free_tip=drape>.5f;
            } else tangency=unit(mix(d.field.direction,tri,next.barycentric),tangency);
            ref=next;
            station=p;
            strand.color[j]=sample_base_color(d.input,ref,{.026f,.020f,.015f});
            if (j==1 && drape==0) continue;
            const float u=float(j)/(samples-1), tail=1-u;
            const float rise=std::lerp(.58f*u+.42f*smooth(u),1-tail*tail*tail,drape*(d.closed?.45f:.82f));
            const float loft=lift*depth_scale*rise;
            Vec3f travel=station-source_origin;
            Vec3f n=unit(mix(d.field.smooth_normal,tri,ref.barycentric),root.normal);
            if (!d.closed && !d.skin.authored) {
                const auto f=d.skin.source_to_chart[ref.face];
                const auto w=ref.barycentric;
                const auto chart_weights=d.source.sign[ref.face]<0 ? Vec3f{w.x,w.z,w.y}:w;
                travel=mix(d.skin.chart.mesh.vertices,d.skin.chart.mesh.triangles[f],chart_weights)-root.root;
            } else {
                // Follow relief side-to-side while growing forward from the proximal skin.
                const float push=dot(travel,root.normal);
                travel=travel-root.normal*(push-std::clamp(push,-loft*.14f,loft*.32f));
                n=unit(lerp(root.normal,n,d.closed?.24f:.50f),root.normal);
            }
            const float emergence=std::max(loft,.19f*std::lerp(step,std::min(step,3.f),drape));
            const auto free_travel=tangency*(release*root.mask.feather);
            travel=travel+free_travel;
            if (drape>0) {
                // Filter loft independently from the ridge-following walk so a
                // single scallop cannot fan the outer locks apart.
                loft_normal=unit(lerp(n,loft_normal,.54f*drape),n);
                n=loft_normal;
                const auto advance=travel-previous;
                previous=travel;
                const float hang=std::max(u,release/16.f);
                const float pull=drape*(release>0 ? .27f+.69f*smooth((hang-.09f)/.72f)
                                                  : .86f*smooth((u-.22f)/.76f));
                const auto down=fall_direction(d.mouth,root.root+travel+bend,d.mouth_clearance);
                const float sweep=lip*(1-smooth((u-.35f)/.46f));
                const auto direction=unit(lerp(unit(advance,tangency),down,pull*(1-.72f*sweep)),down);
                bend=bend+direction*length(advance)-advance;
                // Guard the actual cheek plane, not a fictitious continuation
                // of the departing tangent. Let the guard fade beyond the rim.
                const float inward=std::min(0.f,dot(bend+free_travel,n)+.18f*emergence);
                bend=bend-n*(inward*(1-smooth(release/7.f)));
            }
            const auto next_center=root.root+travel+bend+n*emergence;
            frame.advance(next_center-center);
            center=next_center;
            if (j==1) continue; // the first handle always uses the exact launch tangent
            const auto clump=root_clump*(smooth(u)*(1-drape));
            auto point=center+clump+frame.side*(retry*splay*u*u)+frame.normal*(retry*hook_span*u*u*u);
            if (wire) {
                const float arch=smooth(u)+.70f*u*std::sin(.5f*turn*u);
                strand.control[j]=point+frame.side*(retry*wire_side*u*u)+frame.normal*(retry*wire_lift*arch);
                continue;
            }
            // Continuous secondary bend, independent of control resolution.
            const float curl=d.options.curl_strength*retry*strand.curl_span*smooth(u);
            const float frizz=frizz_scale*retry*u*u;
            const float ripple=frizz_phase+turn*1.65f*u;
            const float wave_angle=phase+wave*u;
            point=point+frame.side*(curl*std::sin(wave_angle)+frizz*std::sin(ripple))+
                frame.normal*(curl*.34f*std::cos(wave_angle)+frizz*.28f*std::cos(ripple));
            const float taper=drape*smooth((u-.45f)/.55f)*std::max(.38f*jaw,smooth(release/9.f));
            if (taper>0) {
                const float theta=phase+lock_wave*u;
                const float amplitude=d.options.curl_strength*(1+.35f*coarse)*
                    std::min(7.f,.18f*strand_length*retry)*taper;
                const auto hook=frame.side*std::sin(theta)+frame.normal*(.58f*std::cos(theta))+
                    frame.axis*(.22f*std::sin(phase+.5f*lock_wave*u));
                point=point+hook*amplitude;
            }
            strand.control[j]=point;
        }
        // First carve a broad cleft between groups, then taper each sub-tuft
        // around its already gathered guide. Neither pass alters the launch.
        const float hang=drape*smooth(release/9.f);
        if (macro && tuft && freedom*gather>0) {
            const float limit=std::min(9.f,.36f*strand_length*retry);
            gather_lock(strand,*macro,samples,.69f*gather*freedom*retry,limit,d.closed?.36f:.74f,hang,.52f);
        }
        if (guide && share>0) {
            const float limit=std::clamp(strand_length*retry*.28f,.5f,7.f+3.f*hang);
            const float radial=(layer==MTG_LAYER_BODY ? .68f : .54f)*(d.closed ? .60f : 1.f);
            gather_lock(strand,*guide,samples,.96f*share*retry,limit,radial,hang);
        }
        // Validate the coordinates Blender will receive after float rounding,
        // including the precise barycentric root on the exported chart.
        strand.control[0]=d.frame.local(explicit_scalp_world_pin_position(d.skin.chart,root.pin));
        for (unsigned j=1;j<samples;++j) strand.control[j]=d.frame.local(d.frame.world(strand.control[j]));
        const unsigned slides=nominal>32.f && retry>=.66f ? 2u : unsigned(retry==1.f);
        for (unsigned attempt=0;attempt<=slides;++attempt) {
            bool clear=true, adjusted=false;
            float arc=0;
            for (unsigned i=0;i<weights.size();++i) {
                Bezier b{};
                const auto origin=strand.control[i];
                for (int j=0;j<4;++j) {
                    b[j]=origin;
                    for (int k=1;k<4;++k) b[j]=b[j]+(strand.control[i+k]-origin)*weights[i][j][k];
                }
                if (!clear_curve(d,b,root.normal,0,i==0)) {
                    if (drape>0 && attempt<slides)
                        adjusted=deflect_tip(d,root,b,i,{strand.control.data(),samples},step);
                    clear=false;
                    break;
                }
                arc+=(length(b[3]-b[0])+length(b[1]-b[0])+length(b[2]-b[1])+length(b[3]-b[2]))*.5f;
            }
            if (adjusted) continue; // certify every span again after a slide
            if (!clear || arc<.10f) break;
            strand.control_length=0;
            for (unsigned j=1;j<samples && clear;++j) {
                const float span=length(strand.control[j]-strand.control[j-1]);
                clear=span>0;
                strand.control_length+=span;
            }
            if (clear) {
                // Measure the final shaft against the certified parent polyline,
                // not against its tip (which would mistake stagger for a cleft).
                float gap=0;
                if (macro && freedom>0) {
                    const auto& spine=macro->curve.control;
                    float ds=inf;
                    for (unsigned k=1;k<samples;++k)
                        ds=std::min(ds,segment_distance_sq(strand.control[samples/2],spine[k-1],spine[k]));
                    gap=smooth((std::sqrt(ds)-2.5f)/6.f)*gather*freedom;
                }
                strand.crevice=1-(1-valley)*(1-gap);
                strand.length=arc;
                strand.deflected=attempt!=0;
                return strand;
            }
            break;
        }
    }
    return {};
}

void append_curve(GroomStorage& out, const Frame& frame, const Follicle& root, const Strand& strand,
        const Topology& source, unsigned points, bool guide) {
    auto& curve=out.curves;
    auto& p=out.points;
    auto& chart=out.scalp;
    const auto triangle=root.pin.triangle;
    const auto i0=chart.triangle_indices[3*triangle], i1=chart.triangle_indices[3*triangle+1], i2=chart.triangle_indices[3*triangle+2];
    const auto b=root.pin.barycentric;
    // Match the exact emitted float chart. Accumulate in double before rounding once.
    const auto interp=[&](const auto& values, int stride, int lane) {
        return static_cast<float>((double(values[stride*std::size_t(i0)+lane])*b.x+double(values[stride*std::size_t(i1)+lane])*b.y+
            double(values[stride*std::size_t(i2)+lane])*b.z)/(double(b.x)+b.y+b.z));
    };
    curve.offsets.push_back(curve.offsets.back()+static_cast<int>(points));
    curve.root_uv.insert(curve.root_uv.end(),{interp(chart.vertex_uv,2,0),interp(chart.vertex_uv,2,1)});
    curve.root_triangle.push_back(triangle);
    push(curve.root_barycentric,b);
    curve.groom_guide.push_back(guide);
    curve.lock_id.push_back(strand.guide);
    curve.parent_lock_id.push_back(root.parent);
    curve.parent_u.push_back(-1);
    curve.guide_curve_index.push_back(strand.guide);
    curve.volume_layer.push_back(strand.layer);
    const float depth_at_root=std::min(.30f,strand.depth);
    curve.volume_depth.push_back((strand.depth+depth_at_root)*.5f);
    curve.feather_tip.push_back(strand.feather_tip);
    curve.density_key.push_back(random(root.key,14));
    curve.flyaway_key.push_back(random(root.key,15));
    curve.source_component.push_back(source.component[root.source.face]);
    curve.attachment_component.push_back(-1);
    curve.foreground_tier.push_back(MTG_TIER_BODY);
    curve.updo_region.push_back(-1);
    curve.braid_bundle.push_back(-1);
    curve.scalp_gather_end.push_back(2);
    const auto distances=control_distances(strand,points);
    // Visibility, not pigment. Packing shields the core even at mid-shaft,
    // but ceases to occlude a bristle once it emerges above the canopy.
    constexpr std::array exposure{.48f,.88f,1.f,1.f};
    constexpr std::array shielding{.15f,.18f,.040f,.012f};
    const float root_light=.18f+.11f*strand.depth+.18f*(1-strand.packing);
    const float tip_light=exposure[strand.layer]-shielding[strand.layer]*strand.packing;
    const auto normal=frame.rotate(root.normal);
    for (unsigned j=0;j<points;++j) {
        const float u=distances[j]/distances[points-1];
        const auto world=j ? frame.world(strand.control[j]) : Vec3f{
            interp(chart.positions_xyz,3,0),interp(chart.positions_xyz,3,1),interp(chart.positions_xyz,3,2)};
        push(p.positions_xyz,world);
        const float shaft=u<=.55f ? std::lerp(1.f,.76f,smooth(u/.55f)) :
            std::lerp(.76f,strand.tip_ratio,smooth((u-.55f)/.45f));
        const float gauge=strand.radius*shaft;
        p.radius.push_back(static_cast<float>(gauge/frame.millimeters_per_bu));
        const auto& color=strand.color[j];
        p.source_color_rgba.insert(p.source_color_rgba.end(),{color[0],color[1],color[2],1});
        const float emergence=smooth(u);
        const float depth=std::lerp(depth_at_root,strand.depth,emergence);
        p.ombre_factor.push_back(.45f*u);
        p.volume_depth.push_back(depth);
        const float shade=strand.crevice*(.74f+.26f*smooth(u/.42f))*(1-smooth((u-.52f)/.48f));
        const float light=std::lerp(root_light,tip_light,emergence);
        p.inner_ao.push_back(std::clamp(std::lerp(light,.18f,shade),.18f,1.f));
        push(p.surf_normal_xyz,normal);
        push(p.ribbon_normal_xyz,normal);
        p.parent_point_u.push_back(-1);
        p.xpbd_bind_u.push_back(u);
    }
}

void allocate_point_channels(PointStorage& p, std::size_t count) {
    p.positions_xyz.reserve(3*count);
    p.radius.reserve(count);
    p.source_color_rgba.reserve(4*count);
    p.ombre_factor.reserve(count);
    p.volume_depth.reserve(count);
    p.inner_ao.reserve(count);
    p.surf_normal_xyz.reserve(3*count);
    p.ribbon_normal_xyz.reserve(3*count);
    p.parent_point_u.reserve(count);
    p.xpbd_bind_u.reserve(count);
    // Curl, frizz and clumping have already been evaluated into the controls.
    // Keep the external finish budget closed so transport cannot undo clearance.
    p.clump_offset_xyz.resize(3*count);
    p.finish_allowance.resize(count);
    p.ribbon_spread_xyz.resize(3*count);
    p.ribbon_finish.resize(count);
    p.outward_allowance.resize(count);
    p.flyaway_gain.resize(count);
    p.cav_eligible.resize(count);
    p.cav_3q.resize(count);
}

} // namespace

GroomStorage solve_facial_hair(const MeshView& input, const MtgFacialGroomConfig& options,
        const ExplicitScalpInput* base, const MeshView* collider_input, CanonicalFrame& legacy_frame,
        MtgSolveStats& stats) {
    const auto start=Clock::now();
    const auto& preset=presets[options.preset];
    const unsigned points=options.points_per_curve ? options.points_per_curve : preset.controls;
    const unsigned guides=options.guide_count ? options.guide_count : preset.guide_count;
    const auto render_budget=std::round(double(options.render_count ? options.render_count : preset.render_count)*
                                        fallback(options.density_scale,1));
    // Bound simultaneous candidate and output allocations on wasm32 as well as
    // signed point offsets. This also bounds all 4-float channel byte products.
    if (render_budget>500000 || (render_budget+guides)*points>5000000)
        throw SolveError(MTG_LIMIT_EXCEEDED,"Facial render density or point budget exceeds solver limits");
    const auto renders=static_cast<unsigned>(std::max(1.,render_budget));
    auto topo=topology(input);
    const auto frame=frame_for(topo,options);
    Bounds bounds;
    for (auto& p : topo.mesh.vertices) p=frame.local(p);
    for (auto face : topo.faces) for (auto v : topo.mesh.triangles[face]) bounds.include(topo.mesh.vertices[v]);
    const bool closed=(options.flags&MTG_FACIAL_FLAG_FORCE_CLOSED_VOLUME) ||
        (!(options.flags&MTG_FACIAL_FLAG_FORCE_OPEN_SHELL) &&
         std::all_of(topo.closed.begin(),topo.closed.end(),[](bool value){return value;}));
    stats.analysis_ms=ms(start);
    auto stage=Clock::now();
    auto field=build_field(topo,bounds,options.thread_count);
    const auto& mouth=field.mouth;
    stats.flow_ms=ms(stage);
    stage=Clock::now();
    const auto threads=options.thread_count;
    auto skin=base ? authored_skin(*base,frame,bounds,threads) : inferred_skin(topo,field,frame,bounds,closed,threads);
    const auto collider=collider_input ? std::optional{collision_mesh(*collider_input,frame,threads)} : std::nullopt;
    const auto sculpt=closed && !base ? std::optional{build_sah_bvh(topo.mesh,topo.faces,threads)} : std::nullopt;
    stats.postpass_ms=ms(stage);
    stage=Clock::now();
    const float radius=preset.radius*fallback(options.width_scale,1);
    const Domain domain{input,topo,field,mouth,skin,collider?&*collider:nullptr,sculpt?&*sculpt:nullptr,bounds,frame,
        options,preset,closed,fallback(options.mouth_setback,preset.lip)+radius*1.18f,radius};
    const auto areas=sample_area(domain);
    const auto weights=bezier_weights(points);
    const uint32_t key=options.seed ? options.seed : 519201u;
    auto guide_candidates=distribute(domain,areas,guides+std::max(8u,guides/5),key);
    // Dart-throw real, clearance-certified body spines first. The first rows
    // are both guides and dense parent IDs; a failed spine never owns a tuft.
    std::vector<Follicle> valid_guides;
    std::vector<Strand> valid_guide_shapes;
    valid_guides.reserve(guides);
    valid_guide_shapes.reserve(guides);
    const auto add_guide=[&](const Follicle& root, Strand& strand) {
        strand.guide=static_cast<int>(valid_guides.size());
        valid_guides.push_back(root);
        valid_guide_shapes.push_back(strand);
    };
    const auto spine=[&](int i) { return LockGuide{valid_guides[i],valid_guide_shapes[i]}; };
    const float pitch=std::clamp(std::sqrt(float(areas.area)/74.f),12.f,17.5f);
    GuideIndex parents(domain,valid_guides,pitch);
    std::vector<std::size_t> followers;
    for (std::size_t i=0;i<guide_candidates.size() && valid_guides.size()<guides;++i) {
        auto& root=guide_candidates[i];
        if (parents.find(root,pitch)>=0) {
            followers.push_back(i);
        } else if (auto curve=grow(domain,root,weights)) {
            root.parent=static_cast<int>(valid_guides.size());
            add_guide(root,*curve);
            parents.insert(root.parent);
        }
    }
    if (valid_guides.empty()) throw SolveError(MTG_NO_GROOM,"Facial binding patch could not support any clear guides");
    const auto parent_count=valid_guides.size();
    // Re-query against all accepted centers, not just earlier darts. Commit
    // in candidate order after the parallel read-only pass for stable replay.
    std::vector<std::optional<Strand>> guide_shapes(followers.size());
    parallel_ranges(followers.size(),threads,64,[&](auto first,auto last) {
        for (auto i=first;i<last;++i) {
            auto& root=guide_candidates[followers[i]];
            root.parent=parents.find(root,pitch);
            if (root.parent>=0) guide_shapes[i]=grow(domain,root,weights,spine(root.parent));
        }
    });
    for (std::size_t i=0;i<followers.size() && valid_guides.size()<guides;++i)
        if (guide_shapes[i]) add_guide(guide_candidates[followers[i]],*guide_shapes[i]);
    GuideIndex index(domain,valid_guides,std::max(1.f,std::sqrt(float(areas.area)/valid_guides.size())));
    for (int i=0;i<static_cast<int>(valid_guides.size());++i) index.insert(i);
    auto render_candidates=distribute(domain,areas,renders+std::max(8u,renders/6),key^0x5f356495u,valid_guides);
    // Allocate per-curve scratch in batches, independent of the full render budget.
    GroomStorage result;
    auto& chart=result.scalp;
    chart.positions_xyz.reserve(3*skin.chart.world_vertices.size());
    chart.vertex_uv.reserve(2*skin.chart.vertex_uv.size());
    chart.triangle_indices.reserve(3*skin.chart.mesh.triangles.size());
    for (const auto p : skin.chart.world_vertices) push(chart.positions_xyz,p);
    for (const auto uv : skin.chart.vertex_uv) chart.vertex_uv.insert(chart.vertex_uv.end(),{uv.x,uv.y});
    for (const auto tri : skin.chart.mesh.triangles) chart.triangle_indices.insert(chart.triangle_indices.end(),tri.begin(),tri.end());
    result.curves.offsets.push_back(0);
    const auto cap=(valid_guides.size()+std::min<std::size_t>(render_candidates.size(),renders))*points;
    allocate_point_channels(result.points,cap);
    for (std::size_t i=0;i<valid_guides.size();++i)
        append_curve(result,frame,valid_guides[i],valid_guide_shapes[i],topo,points,true);
    unsigned render_count=0, tip_deflections=0;
    std::array<unsigned,4> layer_counts{};
    std::vector<float> lengths;
    lengths.reserve(renders);
    constexpr std::size_t block=4096;
    std::vector<std::optional<Strand>> shapes(std::min(block,render_candidates.size()));
    for (std::size_t offset=0;offset<render_candidates.size() && render_count<renders;offset+=block) {
        const auto count=std::min(block,render_candidates.size()-offset);
        parallel_ranges(count,options.thread_count,64,[&](auto first,auto last) {
            for (auto i=first;i<last;++i) {
                auto& fiber=render_candidates[offset+i];
                const auto guide=index.find(fiber);
                if (guide<0) { shapes[i].reset(); continue; }
                fiber.parent=valid_guides[guide].parent;
                shapes[i]=grow(domain,fiber,weights,spine(fiber.parent),spine(guide));
            }
        });
        for (std::size_t i=0;i<count && render_count<renders;++i) if (shapes[i]) {
            const auto& strand=*shapes[i];
            append_curve(result,frame,render_candidates[offset+i],strand,topo,points,false);
            lengths.push_back(strand.length);
            tip_deflections+=strand.deflected;
            ++layer_counts[strand.layer];
            ++render_count;
        }
    }
    if (!render_count) throw SolveError(MTG_NO_GROOM,"Facial binding patch could not support any clear render strands");
    auto& p=result.points;
    const auto count=p.radius.size();
    p.clump_offset_xyz.resize(3*count);
    p.finish_allowance.resize(count);
    p.ribbon_spread_xyz.resize(3*count);
    p.ribbon_finish.resize(count);
    p.outward_allowance.resize(count);
    p.flyaway_gain.resize(count);
    p.cav_eligible.resize(count);
    p.cav_3q.resize(count);
    stats.trace_emit_ms=ms(stage);
    stage=Clock::now();
    stats.input_vertex_count=static_cast<uint32_t>(input.world_positions_xyz.size()/3);
    stats.input_triangle_count=static_cast<uint32_t>(input.triangle_indices.size()/3);
    stats.active_triangle_count=static_cast<uint32_t>(topo.faces.size());
    stats.degenerate_triangle_count=stats.input_triangle_count-stats.active_triangle_count;
    stats.guide_curve_count=static_cast<uint32_t>(valid_guides.size());
    stats.macro_lock_count=static_cast<uint32_t>(parent_count);
    stats.render_curve_count=render_count;
    stats.surface_support_p50_mm=stats.surface_support_p90_mm=-1;
    legacy_frame.origin_world={frame.origin.x,frame.origin.y,frame.origin.z};
    legacy_frame.front_axis=frame.forward_id<=4 ? frame.forward_id : MTG_FRONT_POS_X;
    legacy_frame.world_units_per_canonical_unit=1/frame.millimeters_per_bu;
    legacy_frame.meters_per_world_unit=frame.millimeters_per_bu/1000;
    legacy_frame.groom_meters_per_canonical_unit=.001;
    legacy_frame.front_confidence=options.forward_axis ? 1.f : 0.f;
    const auto middle=lengths.begin()+lengths.size()/2;
    std::nth_element(lengths.begin(),middle,lengths.end());
    std::ostringstream json;
    json.imbue(std::locale::classic());
    json<<std::setprecision(9)<<"{\"solver_mode\":\"facial\",\"topology_kind\":\""
        <<(closed?"closed_volume":"open_shell")<<"\",\"binding_kind\":\""
        <<(base?"explicit":closed?"proximal_patch":"inner_offset")<<"\",\"scale_factor\":"<<frame.millimeters_per_bu/1000
        <<",\"world_units_per_mm\":"<<1/frame.millimeters_per_bu<<",\"forward_axis\":"<<frame.forward_id
        <<",\"up_axis\":"<<frame.up_id<<",\"mouth_loop_detected\":"<<(mouth.active()?"true":"false")
        <<",\"boundary_loop_count\":"<<topo.loops.size()<<",\"nonmanifold_edge_count\":"<<topo.nonmanifold_edges
        <<",\"uv_fallback_faces\":"<<skin.uv_fallback_faces
        <<",\"proxy_relaxed_vertices\":"<<skin.proxy_relaxed_vertices
        <<",\"proxy_raw_fallback_vertices\":"<<skin.proxy_raw_fallback_vertices
        <<",\"render_tip_deflections\":"<<tip_deflections
        <<",\"mouth_setback_mm\":"<<domain.mouth_clearance<<",\"strand_length_mm_p50\":"<<*middle
        <<",\"macro_lock_count\":"<<parent_count
        <<",\"guide_count\":"<<valid_guides.size()<<",\"render_count\":"<<render_count
        <<",\"guide_budget\":"<<guides<<",\"render_budget\":"<<renders
        <<",\"layer_counts\":["<<layer_counts[0]<<','<<layer_counts[1]<<','<<layer_counts[2]<<','<<layer_counts[3]<<']';
    if (base) {
        json<<",\"explicit_scalp_face_map\":[";
        for (const auto& binding : skin.chart.face_binding) {
            if (&binding!=skin.chart.face_binding.data()) json<<',';
            json<<'['<<binding.original_triangle<<','<<unsigned(binding.original_corners[0])<<','
                <<unsigned(binding.original_corners[1])<<','<<unsigned(binding.original_corners[2])<<']';
        }
        json<<']';
    }
    stats.bake_pack_ms=ms(stage);
    stats.elapsed_ms=ms(start);
    json<<",\"stage_timings_ms\":{\"topology\":"<<stats.analysis_ms<<",\"flow\":"<<stats.flow_ms
        <<",\"binding\":"<<stats.postpass_ms<<",\"strands_and_pack\":"<<stats.trace_emit_ms
        <<",\"diagnostics\":"<<stats.bake_pack_ms<<",\"total\":"<<stats.elapsed_ms<<"}}";
    result.stats_json=json.str();
    return result;
}

} // namespace mtg
