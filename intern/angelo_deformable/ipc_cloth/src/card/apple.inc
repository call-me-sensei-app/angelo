  // Part of Solver::Self on a Mac: what the crew does on a CUDA card, one frame by step.inc. Here each stage is a launch and the order is
  // kept on this side. There and back takes as long as sixty stages, and step.inc reads some ten times a step. So this side runs ahead:
  // it guesses that it would read what it read at the same place of the step before, and goes on. The card compares, and where a guess
  // was wrong it stands still from there on (note, in kernels.metal). Then the frame is gone through once more, with what was really
  // read up to that place and nothing launched, and from there on anew. So the result does not depend on any guess.
  std::vector<int> rungs;            // where the nodes of each height begin in on.rung
  std::map<int, ::Seen> habit;       // what was read last at each place of a step
  std::map<uint64_t, ::Seen> path;   // the same by what had been read in the step before it: a step that searches anew reads other numbers from there on
  struct Again {};
  struct Size { // a number of items: what this side takes it for, how many are launched, and where the card finds the true one
    int value = 0, room = 0, read = -1, more = 0;
    operator int() const { return value; }
  };
  friend Size operator+(Size a, int b) { return {a.value + b, a.room + b, a.read, a.more + b}; }
  friend Size operator-(Size a, int b) { return a + -b; }
  static constexpr int LATELY = 3;
  std::deque<int> turns[30]; // iterations in this round of the last steps
  int itsBefore = 0; // at the round before
  double lookedAt = 0;
  Told crew() {
    std::vector<::Seen> heard; // of this frame
    std::vector<int> plan; // how many iterations were launched at once, by the reads before
    ((Loop *)gpu->at(on.loop))->halt = 0;
    for (;;)
      try {
        size_t before = heard.size();
        Told told = order(heard, plan);
        if (heard.size() == before) // with all that was really read, also where it comes to an end
          return told;
      } catch (Again) {
        ((Loop *)gpu->at(on.loop))->halt = 0;
        plan.resize(std::min(plan.size(), heard.size()));
      }
  }
  Told order(std::vector<::Seen> &heard, std::vector<int> &plan) {
    const auto &G = on;
    Told told{};
    float sum[1][1]{};
    bool fresh = true; // the frame has just begun
    auto min = [](auto a, decltype(a) b) { return std::min(a, b); };
    auto max = [](auto a, decltype(a) b) { return std::max(a, b); };
    auto blocks = [](int items) { return (items + 255) / 256; };
    const size_t old = heard.size();
    size_t reads = 0;
    int nth = 0; // round of the step
    int since = 0; // steps since the last search
    bool easy = false; // whether it matters for the next step that this one went easily
    struct Times { // each place of step.inc was read in this step
      int n[4096] = {}, used[256], count = 0;
      int &operator[](int k) { return n[k] || count == 256 ? n[k] : (used[count++] = k, n[k]); }
      void clear() { while (count) n[used[--count]] = 0; }
      bool empty() const { return !count; }
    } times;
    uint64_t trail = 0; // what this step has read, as far as its way hangs on it
    auto follow = [&](const ::Seen &s, int line) {
      const int crowd = CROWD_OF(s.count[0], s.count[1], G.n, G.maxPairs, G.maxTouch - G.ties);
      int none = 0;
      for (int k : {2, 4, 7, 9, 11})
        none |= (s.count[k] == 0) << k;
      trail = (trail ^ uint64_t(none | crowd << 12 | (s.over != 0) << 16 | line << 17)) * 0x9E3779B97F4A7C15ull, trail ^= trail >> 29;
    };
    struct Open { size_t read; int place; long sent; bool sure; uint64_t trail; int more; };
    std::deque<Open> open; // reads that the card has not answered yet
    std::deque<long> sent;
    auto live = [&] { return reads >= old; };
    auto send = [&] {
      long k = gpu->send();
      for (auto &q : open)
        q.sent = std::min(q.sent, k);
      if (sent.empty() || sent.back() != k)
        sent.push_back(k);
      return k;
    };
    auto word = [&](auto a) -> card::Word {
      if constexpr (std::is_same_v<decltype(a), Size>) {
        if (a.read >= 0 && size_t(a.read / 16) >= heard.size())
          return {unsigned(a.read / 16 % AHEAD) << 4 | a.read % 16, a.more};
        return a.read < 0 ? a.value : heard[a.read / 16].count[a.read % 16] + a.more;
      } else
        return a;
    };
    auto room = [](auto a) { if constexpr (std::is_same_v<decltype(a), Size>) return a.room; else return int(a); };
    bool judging = false; // that was the last launch
    auto launch = [&](const char *kernel, int groups, auto... a) {
      judging = false;
      if (!live())
        return;
      gpu->launch(kernel, groups, {word(a)...});
      if (gpu->collected() >= 2 * gpu->piece)
        send();
    };
    auto beside = [&] { if (live()) gpu->beside(); }; // the next launch needs nothing of the one before it
    auto run = [&](const char *kernel, auto items, auto... a) { launch(kernel, blocks(room(items)), a...); };
    auto clear = [&](card::Ptr p, size_t words) {
      if (live())
        gpu->clear(p, words, on.loop + offsetof(Loop, halt));
    };
    Size awake;          // of the body, so many are not held
    Size needy;          // pairs that all rounds but the first go through
    int nthShorten = 0;  // round
    Size stuck = {0, -1}; // so many touches were remembered in the last step, -1: nobody knows of what
    auto zero = [&](card::Ptr p, int at, size_t words) {
      if (p == G.stuckKey && stuck.room >= 0) // only the places that were taken: the whole table is megabytes
        run("unstick", stuck, stuck);
      else
        clear(p + 4ull * at, words);
      if (p == G.stuckKey)
        stuck = {};
    };
    auto repeat = [&](Size items, auto, auto... a) { run("shortenAgain", items, items, a...); };
    auto stage = [&](const std::string_view name, const char *kernel, auto items, auto... a) {
      if constexpr (sizeof...(a) == 4)
        return nthShorten++ ? repeat(needy, a...) : run("shortenFirst", items, a...);
      run(kernel, items, a...);
      if (name == "clean")
        nthShorten = 0;
      if (name == "refit") // by whoever comes second on the way up, but groups don't see each other's writes here
        for (size_t k = 0; k + 1 < rungs.size(); k++) {
          if (rungs.back() - rungs[k] > 512 && k + 2 < rungs.size())
            run("raise", rungs[k + 1] - rungs[k], rungs[k], rungs[k + 1] - rungs[k]);
          else { // the top all in one group
            std::vector<card::Word> all{int(rungs.size() - k)};
            all.insert(all.end(), rungs.begin() + k, rungs.end());
            if (live())
              gpu->launch("top", 1, all.data(), all.size());
            break;
          }
        }
      if (name == "begin" && G.n > G.c)
        clear(G.blockCount, blocks(G.n - G.c)), run("wake", G.n - G.c), run("waken", G.n - G.c);
      if constexpr (std::is_same_v<decltype(items), Size>) {
        if (name == "stick")
          stuck = items;
      }
      if (name == "search")
        since = 0;
    };
    // Takes the answers up to a launch, all by default.
    auto answers = [&](long until) {
      gpu->wait(until);
      if (o.look && cloth::now() - lookedAt > .05) // stopped? Then this throws and the frame is not taken. It may ask Python, so not at each answer
        o.look(), lookedAt = cloth::now();
      while (!open.empty() && open.front().sent <= until) {
        auto q = open.front();
        open.pop_front();
        const auto &s = ((const ::Seen *)gpu->at(on.seen))[q.read % AHEAD];
        heard.push_back(s), habit[q.place] = path[q.trail] = s;
        if (const int n = q.place / 64 - 2002; n >= 0 && n < 30) // after round n of the iterations: how many were they?
          turns[n].push_back(s.its - (n ? itsBefore : 0)), itsBefore = s.its, turns[n].size() > LATELY ? turns[n].pop_front() : void();
        heard.back().count[2] |= q.more; // one round more than it took: nothing happened in it
        if (q.sure && s.strayed) {
          gpu->wait();
          throw Again{};
        }
      }
    };
    // One read. over: it is of use only if the iterations are through.
    auto look_ = [&](int line, bool over) -> ::Seen {
      const size_t r = reads;
      if (r < old && !times.empty())
        return times[line]++, reads++, follow(heard[r], line), heard[r];
      const int place = line * 64 + std::min(63, times.empty() ? times[line]++, since : times[line]++); // the first is whether all are still in the room that was searched
      const uint64_t here = trail ^ uint64_t(place) << 40;
      if (r < old)
        return reads++, follow(heard[r], line), heard[r];
      auto h = habit.find(place);
      auto p = path.find(here);
      bool sure = h != habit.end() && (!over || h->second.over);
      ::Seen s{};
      int none = 0;
      if (sure) {
        s = p != path.end() && (!over || p->second.over) ? p->second : h->second, s.left = 0;
        for (int k : {1, 3, 6, 12})
          s.count[k] = std::max(s.count[k], h->second.count[k]);
        auto wide = [](int k, int most) { return std::min(most, k + k / 4 + 256); };
        for (int k = 0; k < 12; k++)
          none |= (s.count[k] == 0) << k;
        const int crowd = CROWD_OF(s.count[0], s.count[1], G.n, G.maxPairs, G.maxTouch - G.ties);
        launch("note", 1, int(r % AHEAD), 1, none, crowd, wide(s.count[0], G.maxPairs), wide(s.count[1], G.maxTouch - G.ties), wide(s.count[3], G.maxPairs), wide(s.count[6], G.maxPairs), wide(s.count[12], G.n - G.c), int(over), easy ? int(3 * s.its < G.easy) : 2);
      } else
        launch("note", 1, int(r % AHEAD), 0, 0, 0, 0, 0, 0, 0, 0, 0, 0);
      open.push_back({r, place, LONG_MAX, sure, here, sure && s.count[2]});
      if (!sure) {
        answers(send());
        s = heard[r];
      } else {
        if (gpu->collected() >= gpu->piece)
          send();
        while (sent.size() > 1)
          answers(sent.front()), sent.pop_front();
      }
      return reads++, follow(s, line), s;
    };
    auto read = [&](Size *count, int line) {
      const int r = reads;
      auto s = look_(line, false);
      if (size_t(r) < heard.size()) // answered in the meantime
        s = heard[r];
      auto wide = [](int k, int most) { return std::min(most, k + k / 4 + 256); };
      for (int k = 0; k < 12; k++) {
        int most = k == 1 ? G.maxTouch - G.ties : G.maxPairs;
        bool sure = size_t(r) < heard.size();
        count[k] = {s.count[k], sure ? s.count[k] : wide(s.count[k], most), sure ? -1 : r * 16 + k, 0};
      }
      const bool sure = size_t(r) < heard.size();
      awake = {s.count[12], sure ? s.count[12] : wide(s.count[12], G.n - G.c), sure ? -1 : r * 16 + 12, 0};
      if (nthShorten == 1)
        needy = count[3];
    };
    // The iterations run ahead by themselves. first as in across_, 0: goes on; ask: may it be the end?
    auto ease = [&](auto touches, int move, int up) {
      run("easeStart", G.worn * 8, move, up);
      float d = EASE_WIDE / EASE_MID;
      for (int k = 0; k < EASE; k++) {
        float e = 1 / (2 * EASE_MID / EASE_WIDE - d);
        run("easePull", touches, move, touches), run("easeMove", G.worn * 8, move, e * d, 2 * e / EASE_WIDE), d = e;
      }
      run("easeEnd", G.worn, move, up);
    };
    auto rest = [&](auto touches, int move, bool ask, int both) {
      const int items = (G.worn + room(awake)) * 8;
      run("rest", items, touches, move);
      if (G.hangs) {
        if (both)
          ease(touches, move, 0);
        run("downCorner", G.c - G.worn, move, both);
        if (both)
          ease(touches, move, 1);
        run("up", items, move, both);
      }
      launch("left", 1, move, int(ask), blocks(G.c - G.worn) + blocks(items), 0);
      if (ask)
        run("judged", G.plots * 8), judging = !G.bags;
    };
    auto iterate = [&](int most, auto touches, bool begins, int round, int both) {
      const int points = G.worn + room(awake), corners = G.c - G.worn;
      for (int j = 0; j < most;) {
        // As many as it took at most lately in this round of a step, and one more: one that finds nothing to do costs a third of one that does.
        const int line = 3000 + std::min(round, 31);
        int n = most - j;
        if (plan.size() <= reads)
          plan.resize(reads + 1);
        if (plan[reads])
          n = plan[reads];
        else {
          const auto &lately = turns[std::min(round - 1, 29)];
          if (!lately.empty())
            n = std::min(n, j ? 4 : *std::max_element(lately.begin(), lately.end()) + 1);
          plan[reads] = n;
        }
        for (int end = j + n; j < end; j++) {
          int first = j ? 0 : begins ? 1 : 3;
          if (G.bags)
            clear(G.lean, 2 * G.bags);
          if (judging)
            beside();
          run("turn", points + corners, first);
          if (G.cells)
            run(G.cells > MANY ? "innerMany" : "inner", G.cells > MANY ? G.cells : G.cells * 8), beside(), run("hung", G.hangs);
          run("across", points * 8, first), beside(), run("between", touches, first, touches);
          if (corners)
            beside(), run("acrossCorner", corners);
          launch("line", 1, first, blocks(corners) + blocks(points * 8), blocks(room(touches)));
          run("go", touches + points, points, touches, 1), rest(touches, 1, true, both);
        }
        if (j < most) {
          times[line] = 0;
          if (look_(line, true).over)
            break;
        }
      }
    };
#define SIZE Size
#define ROOM(items) room(items)
#define STAGE(name, items, ...) stage(#name, #name, items, __VA_ARGS__)
#define TOGETHER(name, items, ...) run(#name, 8 * (items), __VA_ARGS__)
#define ZERO(p, at, words) zero(p, at, words)
#define READ read(count, __LINE__)
#define FAIL(why) { if (live()) answers(send()); told.error = why; return told; }
#define LAP(k)
#define SHOW
#define WATCH(k)
#define PACE(size_, before_) (since++, easy = size_ < G.longest && (at + size_) % (2 * size_) == 0, pace = paceFor(size_, before_, G.frame, G.slide_, G.weight), launch("pace", 1, pace.h, pace.inert, pace.eps, pace.enough, pace.before, pace.size, int(fresh)), fresh = false, times.clear(), nth = 0, trail = 0)
#define STARTS (launch("tallyBlocks", blocks(G.n)), launch("tallyStarts", blocks(G.n)))
#define GO(first, move) run("go", touches + G.worn + room(awake), G.worn + room(awake), touches, 0)
#define REST rest(touches, 0, nth++ > 0, both)
#define DRIFT (run("drift", G.c), launch("drifting", 1, blocks(G.c)))
#define DRIFTED launch("drifted", 1)
#define UNDONE { auto l = look_(2000 + std::min(nth, 31), true); left = l.left, lost = !l.over, believed = l.believed, its = l.its; }
#define ITERATE(most) iterate(most, touches, its == 0, nth, both)
#define RESUME
#define PAUSE
#include "step.inc"
#undef RESUME
#undef PAUSE
#undef SIZE
#undef ROOM
#undef STAGE
#undef TOGETHER
#undef ZERO
#undef READ
#undef FAIL
#undef LAP
#undef SHOW
#undef WATCH
#undef PACE
#undef STARTS
#undef GO
#undef REST
#undef DRIFT
#undef DRIFTED
#undef UNDONE
#undef ITERATE
    if (live())
      answers(send());
    return told;
  }
