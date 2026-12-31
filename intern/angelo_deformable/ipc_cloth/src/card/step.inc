// SPDX-License-Identifier: MIT OR Apache-2.0
// One frame in small steps. Read twice: by the host, which launches every stage over its items, and by the
// crew, one block of threads that goes through the stages of a small scene by itself. G is what lies on the
// device; STAGE runs a kernel over so many items, TOGETHER with a team for each, READ brings the counters, ZERO clears words,
// DRIFT works out how the cloth moves as a whole, UNDONE says what is left, ITERATE goes on until nothing is or so many times.
// PAUSE: a launch that has gone on for long ends there, and the next one goes on from the same place (RESUME, which says so in `back`).
// Of a counter only whether it is 0 may be asked, those of pairs and touches are also numbers of items (SIZE): Metal's host guesses them.
SIZE count[12]{}, pairs{}, near_{}, touches{};
float ahead = 4; // for so many steps the room is searched
int held = 0; // for so many the last one was enough
auto look = [&] {
  for (;; ahead = 1) { // more than there will ever be room for: once more for this step alone
    ZERO(G.count, 0, 1);
    ZERO(G.drift, 0, 3);
    STAGE(boxes, G.n, ahead, G.around);
    STAGE(clean, G.nodes, 0);
    STAGE(refit, G.leaves, 0);
    STAGE(search, G.n + G.c + 2 * G.clothEdges, 0);
    READ;
    pairs = count[0], told.looks++, told.pairs = told.pairs > pairs ? told.pairs : pairs;
    if (pairs <= G.maxPairs)
      break;
    if (!G.filled || ahead <= 1) {
      told.pairs = pairs; // of this one, not of one that has been given up
      return false;
    }
  }
  // The next one is for as long as this one's forerunner lasted, unless that means too many pairs: every step goes through all.
  ahead = pairs > CROWDED * G.n || (held && 2 * held < ahead) ? max(1.f, ahead / 2) : pairs < SPARSE * G.n && held >= ahead ? min(8.f, 2 * ahead) : ahead;
  held = 0;
  return true;
};
// Shorten the moves until no pair comes closer than it may.
bool cut = false;
auto limit = [&](float roomy, bool all) {
  STAGE(clean, G.n, 2);
  SIZE m = all ? pairs : near_;
  for (int k = 0; k <= 200; k++) {
    ZERO(G.count, 2, 2);
    STAGE(shorten, m, m, roomy, int(all), (k >= 40) + (k >= 199));
    STAGE(settleAllow, G.n, 0);
    READ;
    told.rounds++;
    if (!count[2]) {
      cut = k > 0;
      return true;
    }
  }
  return false;
};
Pace pace = {};
// A step that gives up is not taken: up to `finish` nothing has changed, so it is done again as two halves. Where it goes easily they double.
int at = 0, size = G.longest;
int lost_ = 0; // steps at the finest without a balance, one after another. After some the next get fewer iterations: a scene that has none ends, too
bool again = false, known = false; // the pairs, as long as everybody stays in the room that was searched
int both = 0, slot = 0, its = 0, span = 16, round = 0; // of a step's iterations
float believed = 0;
bool back = false;
// Too much comes together. The host makes more room, and where that has an end (filled) shorter steps meet less at once.
auto crowded = [&] {
  if (!G.filled || size <= G.finest)
    return false;
  size /= 2, again = true, known = false, told.halved++;
  return true;
};
RESUME;
if (!back) {
  ZERO(G.count, 5, 1); // moves cut, over the whole frame
  ZERO(G.stuckKey, 0, 2 * G.stuckSize); // what is stuck is remembered from step to step, not from frame to frame: a saved cloth needs no more than its places and speeds
}
while (at < FRAME) {
  if (!back) {
    PACE(size, again || !at ? 0 : pace.h);
    ZERO(G.count, 0, 5);
    ZERO(G.count, 6, 2);
    if (G.thrusts > 0 || G.breezes)
      STAGE(blow, G.c, 0);
    if (G.n > G.c && at % (FRAME / 8) == 0 && !again) {
      ZERO(G.count, 8, 1);
      STAGE(spans, G.n, float(at) / FRAME, 1 / 8.f);
      STAGE(clean, G.nodes, 0);
      STAGE(refit, G.leaves, 0);
      STAGE(caught, G.n + G.clothEdges + G.clothFaces, 0);
      STAGE(stays, G.faces - G.clothFaces, 0);
    }
    STAGE(begin, G.n, float(at) / FRAME, float(at + size) / FRAME, int(again || !at || lost_)); // forces that found no balance are nothing to make up for
    DRIFT;
    if (known) {
      STAGE(roomy, G.n, 0);
      READ;
      known = !count[4];
    }
    if (!known && !look()) {
      if (crowded())
        continue;
      FAIL(1);
    }
    known = true;
    LAP(0);
    if (!at && G.newly) {
      ZERO(G.cram, 0, G.n);
      STAGE(crammed, pairs, pairs);
    }
    STAGE(place, pairs, pairs, 1, float(at) / FRAME);
    READ;
    near_ = count[6], touches = count[1] + G.ties, told.touches = told.touches > touches ? told.touches : touches;
    if (touches > G.maxTouch) {
      if (crowded())
        continue;
      told.touches = touches;
      FAIL(2);
    }
    ZERO(G.cnt, 0, G.n + 1);
    STAGE(owners, touches - G.ties, touches - G.ties);
    STARTS;
    STAGE(ownersFill, touches - G.ties, touches - G.ties);
    STAGE(touchUp, touches - G.ties, touches - G.ties);
    if (!limit(.5f, false))
      FAIL(3);
    STAGE(settleAllow, G.n, 1);
    LAP(1);
    if (G.ties)
      STAGE(ties, G.ties, touches - G.ties, float(at + size) / FRAME);
    ZERO(G.cnt, 0, G.n + 1);
    ZERO(G.count, 11, 1);
    STAGE(tally, touches, touches);
    STARTS;
    STAGE(tallyFill, touches, touches);
    STAGE(settle, 4 * ROOM(touches), RUN);
    for (int run = RUN, other = 1; run < ROOM(touches); run *= WAYS, other = 1 - other) // no row is longer than there are touches
      STAGE(merge, 4 * ROOM(touches), run, other);
    if (ROOM(touches) > LONG)
      TOGETHER(bunches, 4 * ROOM(touches) / BUNCH, 0);
    STAGE(strains, G.tris, 0);
    STAGE(means, G.c, 0);
    TOGETHER(rubPoints, G.n, 0);
    STAGE(rubTouches, touches, touches);
    STAGE(meetings, touches, touches);
    both = 0;
    if (G.hangs) {
      READ;
      both = count[11] != 0;
    }
    LAP(2);
    slot = 0, its = 0, span = 16, round = 0, believed = 0;
  }
  back = false;
  const int most = G.last >> (lost_ < 12 ? lost_ / 4 : 3);
  float left = 0, lost = 0;
  bool gone = false; // given up
  auto done = [&] {
    UNDONE;
    SHOW;
    return left < pace.enough && lost == 0;
  };
  for (;; round++) {
    PAUSE;
    STAGE(places, G.c, 0);
    if (round) {
      STAGE(strains, G.tris, 0);
      STAGE(means, G.c, 0);
    }
    STAGE(tensions, G.tris + G.curved, 0);
    if (G.bags) {
      ZERO(G.volume, 0, 2 * G.bags);
      STAGE(volumes, G.tris + G.hems, 0);
    }
    if (G.cells)
      TOGETHER(cubes, G.cells + G.hangs, 0);
    TOGETHER(forces, G.worn, 0);
    if (G.cells)
      STAGE(forcesCorner, G.c - G.worn, 0);
    LAP(3);
    GO(0, 0);
    REST;
    // Done if that holds with the cloth's forces as they are here, not only as they were expected. Where they are
    // far from it threads have come taut or gone slack on the way: then a round is shorter, and no step ends there.
    if (round && done())
      break;
    float leap = round ? left / (believed + pace.enough) : 1;
    told.jump = told.jump > leap ? told.jump : leap;
    if (size > G.finest ? its >= G.easy : its >= most && (leap < 4 || its >= 2 * most)) {
      told.worst = told.worst > leap ? told.worst : leap, gone = true;
      break;
    }
    span = leap > 8 ? (span > 4 ? span / 2 : 4) : leap < 2 ? (span < 16 ? 2 * span : 16) : span;
    ITERATE(min(span, (size > G.finest ? G.easy : 2 * most) - its));
    believed = left;
    LAP(4);
  }
  told.its += its;
  if (gone && size > G.finest) {
    size /= 2, again = true, told.halved++;
    continue;
  }
  told.left += left > 0 ? sqrtf(left) * pace.h * size / FRAME : 0;
  ZERO(G.count, 4, 1);
  ZERO(G.count, 7, 1);
  STAGE(clean, G.n, 2);
  STAGE(settleAllow, G.n, 2);
  READ;
  bool outside = count[4], all = count[4] || count[7];
  if (outside) {
    if (!look()) {
      if (crowded())
        continue;
      FAIL(1);
    }
    STAGE(place, pairs, pairs, 0, float(at) / FRAME);
  }
  told.wholes += all;
  bool fits = limit(.05f, all);
  if (fits && cut) { // who is held up stays behind the others, and so perhaps outside of a room that goes along with them
    ZERO(G.count, 4, 1);
    STAGE(settleAllow, G.n, 4);
    READ;
    if (count[4]) {
      ZERO(G.drift, 0, 6);
      if (!look()) {
        if (crowded())
          continue;
        FAIL(1);
      }
      STAGE(place, pairs, pairs, 0, float(at) / FRAME);
      told.wholes++, fits = limit(.05f, true);
    }
  }
  if (!fits) {
    if (size <= G.finest)
      FAIL(3);
    size /= 2, again = true, told.halved++;
    continue;
  }
  // What was cut is not what was solved, and what the scene moves is late. Something met in this step that nobody had expected:
  // halves see it coming. At the finest it counts as a step without a balance.
  if (cut) {
    ZERO(G.count, 9, 1);
    STAGE(settleAllow, G.n, 3);
    READ;
    if (count[9] && size > G.finest) {
      size /= 2, again = true, told.halved++;
      continue;
    }
    gone = gone || count[9];
  }
  told.unfinished += gone, told.parts++, lost_ = gone ? lost_ + 1 : 0;
  if (G.hangs)
    STAGE(handed, G.c - G.worn, 0);
  TOGETHER(plots, G.plots, int(G.hangs > 0));
  if (G.flocks) {
    ZERO(G.herd, 0, 18 * G.flocks);
    STAGE(flocks, G.c, 0);
  }
  STAGE(finish, G.n, int(at + size == FRAME) + 2 * int(gone));
  ZERO(G.stuckKey, 0, 2 * G.stuckSize);
  STAGE(stick, touches, touches);
  WATCH(at / size);
  LAP(5);
  DRIFTED;
  held++;
  at += size, again = false;
  if (3 * its < G.easy && size < G.longest && at % (2 * size) == 0)
    size *= 2;
}
READ;
told.cut = count[5], told.crowded = count[8];
