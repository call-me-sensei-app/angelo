// SPDX-License-Identifier: MIT OR Apache-2.0
// What lies on the device, for host and kernels alike.
#ifdef __METAL_VERSION__ // see metal.h
#elif defined __CUDACC__
typedef unsigned long long u64;
typedef long long i64;
#define WIDE(k) __align__(k)
#define WITHIN __device__ inline
#ifdef ASKED // for tests: every list knows how long it is, see asked
__device__ __noinline__ unsigned long long within(unsigned long long i, unsigned long long n, const void *list);
template <class T> struct Span {
  T *at; unsigned long long bytes; const char *name;
  template <class I> __device__ T &operator[](I i) const { return at[within(i, bytes / sizeof(T), this)]; }
  template <class I> __device__ T *operator+(I i) const { return at + within(i, bytes / sizeof(T), this); }
  __device__ operator T *() const { return at; }
  template <class U> __device__ explicit operator U *() const { return (U *)at; }
  __device__ T *operator->() const { return at; }
};
#define PTR(t, name) Span<t> name;
#else
#define PTR(t, name) t *name;
#endif
#else
#define WIDE(k) alignas(k)
#define WITHIN inline
#ifdef ASKED
struct Span {
  unsigned long long at, bytes; const char *name;
  operator unsigned long long &() { return at; }
  Span &operator=(unsigned long long p) { at = p; return *this; }
};
#define PTR(t, name) Span name{0, 0, #name};
#else
#define PTR(t, name) unsigned long long name;
#endif
#endif
struct WIDE(16) Law { float warp[3], weft[3], own[2], buckle[2], all[2]; }; // of both threads: stiffness at 0, bow and end; what the triangles have of it by themselves; where it buckles; in all when pushed
struct WIDE(8) Part { int t; float w; };                  // a touch of a point and its weight in it
struct WIDE(16) Pace { float h, inert, eps, enough, before, size; }; // of a step: seconds, 1 / seconds^2, share of the frame, and seconds of the step before
// Where a launch of the crew has left off, in the middle of a frame: between two rounds of iterations. All else lies on the card.
struct Kept { int off, at, size, held, lost, again, pairs, near_, touches, both, slot, its, span, round; float ahead, believed, next; };
struct WIDE(16) Told { int looks, pairs, rounds, touches, its, unfinished, wholes, cut, crowded, error; int parts, halved; float left, jump, worst; Kept kept; }; // how a frame went. jump: how much more was left in a step that gave up than it had believed
// Metal, where the host runs ahead of the card, see apple.inc. How the iterations stand; asked: 1, the plots are to say whether that is the end, 2: it was.
// halt: the host had guessed wrong, nothing goes on. And what it is told each time that it reads: the counters, whether the iterations are over, how many in this round.
struct WIDE(16) Loop { float sum[2][3], scale, next, go, left, lost, believed; int slot, its, asked, round, halt; };
struct WIDE(16) Seen { int count[13]; float left, believed; int its, over, turns, strayed; };
#define AHEAD 1024 // so many of them
#define CROWDED 16 // pairs a point that are too many, and few enough to search for longer
#define SPARSE 10
// What the order of the stages hangs on: whether there are many or few pairs, and whether they and the touches have room.
#define CROWD_OF(pairs, touches, n, maxPairs, maxTouches) (((pairs) > CROWDED * (n)) * 2 + ((pairs) < SPARSE * (n)) + ((pairs) > (maxPairs)) * 4 + ((touches) > (maxTouches)) * 8)
#define RUN 64 // so many touches of a point are put in order at once, and so many of these runs made one, see settle_
#define WAYS 16
#define BUNCH 128 // so many touches in a row are added up before, where there are more than LONG
#define LONG 1024
#define EASE 4 // turns of the polynomial for skins that touch, and the stiffness it is meant for, see easeStart_
#define EASE_MOST 4.2f
#define EASE_LEAST (3.f / (EASE * EASE + 1))
#define EASE_MID ((EASE_MOST + EASE_LEAST) / 2)
#define EASE_WIDE ((EASE_MOST - EASE_LEAST) / 2)
#define SOFT 4096.f // cellF is counted in shares of the stiffness
#define MANY 4096 // cubes, for which one thread each is better than eight
struct Device {
  // cloth, once
  PTR(int4, sheet) PTR(float4, bb) PTR(float4, stuff) // of a triangle: weights of the first two corners in warp and weft; own warp and weft, area, shear
  PTR(float, pArea) PTR(Law, law) PTR(int, wove)
  PTR(int, rs) PTR(int, rc)
  PTR(int, cs) PTR(int, cc) // corners at a point, in their order around it: triangle, which of the team has the next, 1: that shares an edge, 1: none does before it, corner
  PTR(int, bs) PTR(Part, far) PTR(int, thin) PTR(float, unit) PTR(float, bent) // bending: the others and how stiff; the same in one word each, how much further on it lies and how stiff in units; the point's own
  PTR(int, vt) PTR(int, vs) PTR(float4, vrow) PTR(float4, vturn) PTR(int, gs) PTR(float4, gc) // drawn curved: its points, pushed how much along its three axes; those, and how it is turned. The same by point
  // solids: of a cube its corners, of each eighth the middle of its matter and how much, mu, lambda, damping, 1 / side; then change of shape in each eighth, forces and own stiffness at the corners
  PTR(int, cellV) PTR(float4, cellP) PTR(float4, cellK) PTR(short, cellF) PTR(float3, cellOut) PTR(float, cellD) PTR(float3, cellG) PTR(float4, cellH) PTR(float3, owed) PTR(int, cellFrom) PTR(int, cellAt)
  // what the skin hangs on: three points of it and the cube, where in that and how firm, weights of the three; its force; and by point which of them, how much of it
  PTR(int4, hangV) PTR(float4, hangAt) PTR(float4, hangW) PTR(float3, hangOut) PTR(int, hangFrom) PTR(Part, hangIn) PTR(float, hung)
  // skin as the mean of where it hangs: by corner whose, by skin on which corners, and what a corner feels more with its skin on, N/m; blocks of rest_ and what was left before
  PTR(int, downFrom) PTR(Part, wearing) PTR(int, upFrom) PTR(Part, wearer) PTR(float, dressed) PTR(float3, block0) PTR(float3, block1) PTR(float4, ago) PTR(float4, easeX) PTR(float4, easeR) PTR(float4, easeD) PTR(float4, easeF)
  PTR(int, woven) PTR(float, bears) PTR(float, laden) PTR(float, rated) // kg/m2 behind each point where something touches it, and by what mass it is judged whether a step is done
  // points, anew when the body is cut finer
  PTR(float, mass) PTR(float, drawn) PTR(float, point) PTR(float, half) PTR(float3, still) PTR(int, twin) PTR(char, held)
  PTR(float4, kin) PTR(float, rubs) // of a point: air drag, 1/s, friction on bodies (of a body: of itself there), fabric (without a table: friction on cloth), what goes through it. Friction of two fabrics, if the scene has a table of it, below 0: they go through each other
  PTR(char, open) PTR(float2, away) // what goes through each triangle of the cloth, then through each edge. How far each point stays from bodies, and how much of half their thickness on top of it
  PTR(int2, tieV) PTR(float4, tieK) PTR(float2, tieT) PTR(int, knot) // springs between two points or to the goal: stiffness pulled and pushed, most force, length. Seams: seconds to close, length then, and whether they have; others: damping, 0
  PTR(int3, face) PTR(int, fs) PTR(int, fc) PTR(int2, edge) PTR(float, edgeArea)
  PTR(int4, node) PTR(int, up) PTR(float4, lo) PTR(float4, hi) PTR(int, met) PTR(int, leaf) // node: skip, item, right, kind
  // points, every frame
  PTR(double3, old) PTR(double3, end) PTR(double3, slide) PTR(float, full)
  // state
  PTR(double3, x) PTR(double3, x0) PTR(double3, goal) PTR(double3, was) PTR(double3, origin) PTR(float3, v) PTR(float, soft)
  PTR(float3, thrust) PTR(float3, field)
  PTR(int, flock) PTR(float, share) PTR(u64, herd) // which piece it is of if the rest shape of that has jumped, else -1, and what share of its mass it has
  // a step
  PTR(float3, yr) PTR(float4, d0) PTR(float4, d) PTR(float4, ad) PTR(float4, alone) PTR(float4, toward) PTR(float4, ownA) PTR(float2, ownB) PTR(float, heft) PTR(int4, packs) PTR(float4, tf) PTR(float4, res) PTR(float4, tk0) PTR(float4, tk1) PTR(float4, ap) PTR(float3, plain)
  PTR(float3, slipG) PTR(float3, hereG)
  PTR(float4, boxLo) PTR(float4, boxHi) PTR(float4, roomLo) PTR(float4, roomHi) PTR(float3, drift)
  PTR(float4, tu) PTR(float4, tv_) PTR(float4, tq) PTR(float4, near)
  PTR(float2, pull) PTR(float2, rise) PTR(float2, more) PTR(float2, eNow) PTR(float2, eStep)
  // pairs and touches
  PTR(int4, pv) PTR(float4, pr) PTR(float4, pn) PTR(float, pc) PTR(int, cand) PTR(float, most)
  PTR(int4, tv) PTR(float4, tw) PTR(float4, tn) PTR(float4, tm) PTR(float4, tl) PTR(float4, ts) PTR(float4, tz) PTR(float4, tdz) PTR(float4, tforce)
  PTR(int, pick) PTR(int, order) PTR(int, loose) PTR(int, sorted) PTR(int, from) PTR(Part, in) PTR(int, cnt) PTR(int, blockCount) PTR(float3, fr0) PTR(float3, fr1) PTR(float3, bunch0) PTR(float3, bunch1)
  PTR(unsigned, allow) PTR(unsigned, allowNew)
  PTR(u64, tkey) PTR(unsigned, stuckKey) PTR(float4, stuckAt) // a touch's pair; by pair, its name in two halves, how far friction had given when the last step ended, in parts of what it gives before it slides
  PTR(u64, hkey) PTR(float, hreach) // pairs of neighbours that keep their rest distance
  PTR(float, partA) PTR(float, partB) PTR(float, partC) PTR(float, rz)
  // winding numbers of the body, and places that ask for them
  PTR(int2, wnode) PTR(float4, wmid) PTR(float3, warea) PTR(float3, wtri) PTR(float3, qa) PTR(float3, qb) PTR(float3, qz) PTR(int, qs) PTR(float, qr)
  PTR(int, kind) PTR(int, tight) PTR(float4, spot) PTR(float4, aim) PTR(float, tame) PTR(unsigned, lim) PTR(int, cram) // of skin: where it is and whether cloth is caught there
  PTR(float3, breeze0) PTR(float3, breeze1)
  PTR(float4, lure) PTR(int, astray) // while cloth comes out of something: where each point is pulled, from `centre`, and how hard; 1: passes others of that kind, 2: passes bodies, then 14 bits: which solid it is of, 14: which one it is in and passes, and 1: passes bodies that have that, too
  PTR(int, bagOf) PTR(int, bagAt) PTR(float4, bag) PTR(float4, swell) PTR(u64, volume) PTR(u64, lean) // a bag: sign, room at rest if it holds its air, pressure, and that outside, by a unit of volume of its own
  PTR(int4, hem) PTR(int, hemFrom) PTR(int, hemAt) // sides of sewn bags, between the rims: three points and the bag; by point which of them and which corner. They only hold what is in the bag
  PTR(int, plot) PTR(int, ps) PTR(int, pl) PTR(float4, smooth) PTR(float4, spill) // plots, pieces of cloth some centimetres wide: of a point, their points, and what is left undone all over one
  PTR(int, count) // pairs, touches, bad, changed, out of the room, overflow
  int n, c, tris, faces, clothFaces, edges, clothEdges, nodes, leaves, curved, treeAt[4], treeEnd[4], hashSize, maxPairs, maxTouch, maxIn, filled, plots, kinds, ties, ghosts, strict, apart, fields, cells, hangs, worn, stuckSize, exact; // exact: see Scene; worn: points before the first corner of a cube, c if there is none. filled: there won't be more room for pairs and touches
  float widest; // the furthest that a cloth stays from bodies
  float ajar; // least reach between the sides of a tear, share of the whole. 0: no tears
  float centre[3];
  float frame, clock, slide_, weight, start, depth, push, pace, quick, blend, plainRows, grav[3], thrusts, flesh, crease, firmness, pinched, off, carry, spare, around, fraction, skin, slipping;
  int flocks; // so many pieces whose rest shape has jumped
  int newly; // cloth or a body has just begun, and what they push away gets no speed from it
  float gust[3], rho;
  int lured, breezes; // is anything pulled, is there that or air
  int homes[8], homesCount, wnodes, bags, hems;
  PTR(Told, told) PTR(int, meeting) PTR(Pace, now)
#ifdef ASKED
  PTR(int, asked) // by line of kernels.cu how often something there was no number, and after 3000 by list how often somebody read outside of it
#endif
  PTR(int, rung) PTR(int, awake) PTR(int, taken) PTR(int, needy) PTR(Loop, loop) PTR(Seen, seen) // Metal: nodes of the trees by their height; what of the body is not held in this step, so many are in count[12]; where stick put each touch; pairs that go far enough to meet
  int longest, finest, easy, last, chunk, slack; float losing, brisk, strong; // brisk: how fast the scene moves what it holds. strong: J/kg, what cloth is pulled with when it slips freely. slack: some held cloth gives way.
  // steps in 1024ths of the frame, iterations until one is halved, until it may double, and until the finest gives up
};
#undef PTR
#define FRAME 1024
WITHIN Pace paceFor(int size, float before, float frame, float slip, float weight) {
  float h = frame * size / FRAME;
  return {h, 1 / (h * h), slip * h, weight / (h * h), before > 0 ? before : h, float(size) / FRAME};
}
