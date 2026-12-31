  // Part of Solver::Self: a frame on the card. Here is all that happens on this side, which lays things out,
  // moves the body's skin and cuts it finer where parts of it cross. The kernels do the rest in one launch.
  struct F2 { float x, y; };
  struct F3 { float x, y, z; };
  struct F4 { float x, y, z, w; };
  struct I4 { int x, y, z, w; };
  std::unique_ptr<card::Card> gpu;
  ::Device on{};            // where everything lies there
  std::vector<Tri> laidOut; // faces that the card has
  std::map<card::Ptr *, size_t> had;
  bool dealt = false;       // it has the cloth
  bool shaped = false;      // and laidOut, which may be none
  // The card of another solver, with the room that it has there. What lies in it is laid out anew.
  void takeCard(Self &o) {
    if (!o.gpu)
      return;
    gpu = std::move(o.gpu), on = o.on, dealt = shaped = false;
    for (auto [p, bytes] : o.had)
      had[(card::Ptr *)((char *)&on + ((char *)p - (char *)&o.on))] = bytes;
    o.on = {}, o.had.clear(), o.laidOut.clear();
  }
  static F3 narrow(V3 a) { return {float(a.x), float(a.y), float(a.z)}; }
  void store(card::Ptr &p, size_t bytes, bool spare = true) {
#ifdef ASKED
    (&p)[1] = bytes;
#endif
    if (auto &b = had[&p]; b < bytes)
      gpu->free(p), b = p = 0, p = gpu->room(spare ? bytes * 5 / 4 : bytes), b = spare ? bytes * 5 / 4 : bytes; // room may throw
  }
  template <class T> void give(card::Ptr &p, const std::vector<T> &v) {
    store(p, v.size() * sizeof(T)), gpu->up(p, v.data(), v.size() * sizeof(T)), gpu->wait();
  }
  // Places in the world, which need more digits than a float has. Metal has no double: there they are two floats each.
  void giveWide(card::Ptr p, const std::vector<V3> &v) {
#ifdef __APPLE__
    std::vector<std::array<float, 2>> q(3 * n);
    each(n, [&](int64_t i) {
      for (int k = 0; k < 3; k++) {
        double a = k == 0 ? v[i].x : k == 1 ? v[i].y : v[i].z;
        q[3 * i + k] = {float(a), float(a - float(a))};
      }
    });
    gpu->up(p, q.data(), n * 24);
#else
    gpu->up(p, v.data(), n * 24);
#endif
  }
  std::vector<V3> takeWide(card::Ptr p) {
    std::vector<V3> v(n);
#ifdef __APPLE__
    std::vector<std::array<float, 2>> q(3 * n);
    gpu->down(q.data(), p, n * 24);
    auto sum = [](auto &a) { return double(a[0]) + a[1]; };
    for (int i = 0; i < n; i++)
      v[i] = {sum(q[3 * i]), sum(q[3 * i + 1]), sum(q[3 * i + 2])};
#else
    gpu->down(v.data(), p, n * 24);
#endif
    return v;
  }
#ifdef __APPLE__
#include "apple.inc"
#endif
  static unsigned long long nameOf(const int *v, bool edges) {
    unsigned long long k = edges ? 0x9e3779b97f4a7c15ull : 0x2545f4914f6cdd1dull;
    for (int j = 0; j < 4; j++)
      k = (k ^ (unsigned long long)(v[j] + 1)) * 0xff51afd7ed558ccdull, k ^= k >> 32;
    return k ? k : 1;
  }
  double exact = 3e-6; // m that a step may be off by. Less in solids below 10 cm: in one of 1 cm that is a trembling that turns it as it falls
  // One thread for all that is around a point: their mean, exactly if they differ only by how stiff they are. Else it
  // agrees with the mean at 0 and where the first of them ends its test.
  Thread together(int i, int a) const {
    Mean k;
    double bow = -1, end = 0;
    bool alike = true;
    for (int q = corner.start[i]; q < corner.start[i + 1]; q++) {
      auto &e = el[corner.col[q] / 4];
      auto &o = e.k[a];
      k.add(o.k, e.area);
      if (bow < 0)
        bow = o.bow, end = o.end;
      alike &= o.bow == bow && o.end == end;
      if (o.bow > 0 && (!(end > 0) || o.end < end))
        end = o.end;
    }
    Thread one;
    one.k = k, one.bow = bow, one.end = end;
    if (alike)
      return one;
    double force = 0;
    for (int q = corner.start[i]; q < corner.start[i + 1]; q++)
      force += el[corner.col[q] / 4].area * el[corner.col[q] / 4].k[a](end).force / k.all;
    one.bow = std::clamp(1 - one.k * end / force, 0., .999);
    return one;
  }
  // Whether the card needs to know which fabric a point is of, and has a table of what those do to each other.
  bool tabled() const { return !s.between.empty() || !s.ghost.empty() && s.fabrics.size() > 1; }
  void giveCloth() {
    std::vector<I4> sheet;
    std::vector<F4> bb, stuff;
    std::vector<float> pArea;
    std::map<std::array<float, 12>, int> laws; // most cloth has one or two
    std::vector<int> wove;
    for (size_t t = 0; t < el.size(); t++) {
      auto &e = el[t];
      sheet.push_back({s.sheet[t][0], s.sheet[t][1], s.sheet[t][2], s.fabric.empty() ? 0 : s.fabric[t]});
      bb.push_back({float(e.b[0][0]), float(e.b[1][0]), float(e.b[0][1]), float(e.b[1][1])});
      stuff.push_back({float(e.own[0]), float(e.own[1]), float(e.area), float(e.shear)});
    }
    for (int i = 0; i < c; i++) {
      auto &p = patch[i];
      std::array<float, 12> law{};
      const bool woven = corner.start[i] < corner.start[i + 1]; // else of a solid
      if (woven) {
        for (int a = 0; a < 2; a++) {
          const Thread one = together(i, a);
          law[3 * a] = one.k, law[3 * a + 1] = one.bow, law[3 * a + 2] = one.end;
          law[6 + a] = p.own[a], law[8 + a] = p.buckle[a], law[10 + a] = p.k[a];
        }
      }
      pArea.push_back(woven ? p.area : 1), wove.push_back(laws.emplace(law, int(laws.size())).first->second);
    }
    // Plots of 30 mm, but of 20 points at least: with three or so what they have in common would be chance. From a point
    // outwards along the threads.
    std::vector<int> plot(c, -1), ps{0}, pl;
    for (int a = 0; a < c; a++) {
      if (plot[a] >= 0)
        continue;
      const double full = .03 * .03;
      const size_t least = 20;
      double area = 0;
      plot[a] = ps.size() - 1, pl.push_back(a);
      for (size_t k = ps.back(); k < pl.size(); k++) {
        int i = pl[k];
        area += pArea[i];
        for (int e = mesh.start[i]; e < mesh.start[i + 1] && (pl.size() - ps.back() < least || area + pArea[i] * (pl.size() - k) < full); e++)
          if (int j = mesh.col[e]; plot[j] < 0)
            plot[j] = ps.size() - 1, pl.push_back(j);
      }
      ps.push_back(pl.size());
    }
    on.plots = ps.size() - 1, give(on.plot, plot), give(on.ps, ps), give(on.pl, pl), store(on.smooth, size_t(on.plots) * 16), store(on.spill, size_t(on.plots) * 16);
    // Springs: seams, struts, and points that follow their goal softly.
    std::vector<std::array<int, 2>> ends;
    std::vector<F4> stiff;
    std::vector<F2> closing;
    for (auto &k : seam)
      ends.push_back({k.a, k.b}), stiff.push_back({float(hold(k)), 0, float(std::min(k.force, 1e30)), float(k.from)}),
          closing.push_back({float(k.time), float(std::max(1e-9, closed(k)))});
    for (auto &k : s.struts)
      ends.push_back({k.a, k.b}), stiff.push_back({float(k.pull), float(k.push), 1e30f, float(k.length)}), closing.push_back({float(k.damping), 0});
    for (int i = 0; i < c; i++)
      if (tie[i] > 0 && !held[i])
        ends.push_back({i, -1}), stiff.push_back({float(tie[i]), 0, 1e30f, 0}), closing.push_back({float(s.calm.empty() ? 0 : s.calm[i]), 0});
    give(on.tieV, ends), give(on.tieK, stiff), give(on.tieT, closing), store(on.knot, ends.size() * 4);
    on.ties = ends.size(), on.kinds = tabled() ? s.fabrics.size() : 0; // 0: friction comes from the points' own
    std::vector<float> rub;
    for (int a = 0; a < on.kinds; a++)
      for (int b = 0; b < on.kinds; b++)
        rub.push_back(rubs(a, b));
    give(on.rubs, rub);
    give(on.sheet, sheet), give(on.bb, bb), give(on.stuff, stuff);
    give(on.pArea, pArea), give(on.wove, wove);
    std::vector<::Law> law(laws.size());
    for (auto &[l, k] : laws)
      std::memcpy(&law[k], l.data(), sizeof l);
    give(on.law, law);
    auto [start, col] = inside.none() ? std::pair{mesh.start, mesh.col} : threads();
    give(on.rs, start), give(on.rc, col);
    give(on.cs, corner.start), give(on.cc, fans());
    // Bending. Rows are filled up to eights with entries of the point itself that are 0.
    std::vector<int> bs{0}, thin;
    std::vector<::Part> far;
    std::vector<float> bent(c), unit(c);
    std::vector<int> power(c);
    for (int i = 0; i < c; i++) {
      float most = 0;
      for (int k = bend.k.start[i]; k < bend.k.start[i + 1]; k++)
        if (bend.k.col[k] == i)
          bent[i] = bend.k.val[k];
        else if (float w = bend.k.val[k])
          far.push_back({bend.k.col[k], w}), most = std::max(most, std::abs(w));
      while (far.size() % 8)
        far.push_back({i, 0});
      bs.push_back(far.size()), power[i] = most > 0 ? std::ilogb(most) - 9 : 0, unit[i] = std::ldexp(1.f, power[i]);
    }
    // How stiff in 11 bits, both of a pair rounded alike. That is for the way there; the forces come from the full ones.
    // A fifth faster than those, and beside triangles a few micrometres high it isn't enough: what bends least there is lost in the rounding.
    for (int i = 0; i < c; i++)
      for (int k = bs[i]; k < bs[i + 1]; k++) {
        int up = std::max(0, power[far[k].t] - power[i]), w = up > 10 ? 0 : int(std::lrint(std::ldexp(far[k].w, -power[i] - up))) * (1 << up);
        thin.push_back(int(unsigned(far[k].t - i) << 11 | (unsigned(std::clamp(w, -1023, 1023)) & 2047)));
      }
    give(on.bs, bs), give(on.far, far), give(on.thin, thin), give(on.unit, unit), give(on.bent, bent);
    store(on.ownA, size_t(c) * 16), store(on.ownB, size_t(c) * 8), store(on.heft, size_t(c) * 4);
    std::vector<int> vt, vs{0};
    std::vector<F4> row, all, gc;
    auto word = [](int i) { float f; memcpy(&f, &i, 4); return f; };
    for (auto &b : bend.curved) {
      auto &t = s.sheet[b.tri];
      int m = b.id.size();
      for (int q = 0; q < m; q++) {
        V3 a; // the nine rows only ever turn together
        for (int j = 0; j < 9; j++)
          a += b.rest[j] * b.row[j * m + q];
        row.push_back({float(a.x), float(a.y), float(a.z), word(b.id[q])}), all.push_back(row.back());
        all.back().w = word(4 * int(vt.size()) + int(std::find(t.begin(), t.end(), b.id[q]) - t.begin()));
      }
      while (row.size() % 4)
        row.push_back({0, 0, 0, word(t[0])});
      vt.push_back(b.tri), vs.push_back(row.size());
    }
    for (int k : bend.gather.col)
      gc.push_back(all[k]);
    give(on.vt, vt), give(on.vs, vs), give(on.vrow, row), store(on.vturn, vt.size() * 48);
    give(on.gs, bend.gather.start), give(on.gc, gc);
    on.c = c, on.tris = el.size(), on.clothFaces = clothFaces, on.clothEdges = clothEdges, on.curved = bend.curved.size();
    give(on.bagOf, bagOf), give(on.bagAt, bagAt);
    std::vector<std::array<int, 4>> hem;
    std::vector<std::vector<int>> of(c);
    for (auto &j : sewn)
      for (auto &t : j.sides) {
        for (int a = 0; a < 3; a++)
          of[t[a]].push_back(4 * int(hem.size()) + a);
        hem.push_back({t[0], t[1], t[2], j.bag});
      }
    Csr at;
    list(at, of);
    give(on.hem, hem), give(on.hemFrom, at.start), give(on.hemAt, at.col), on.hems = hem.size();
    store(on.volume, bag.size() * 8), store(on.lean, bag.size() * 16), store(on.swell, c * 16);
    // Neighbours that are closer at rest than the cloth is thick.
    std::vector<std::pair<unsigned long long, float>> close;
    std::vector<Box> fb(clothFaces), eb(clothEdges);
    for (int i = 0; i < clothFaces; i++)
      for (int k : face[i])
        fb[i].add(still[k]);
    for (int i = 0; i < clothEdges; i++)
      for (int k : edge[i])
        eb[i].add(still[k]);
    faceTree[0].refit(fb), edgeTree[0].refit(eb);
    // What goes through each other is never asked for. In turns: whoever stops the bake isn't kept waiting.
    const int items = c + clothEdges, turn = 1 << 13;
    std::vector<std::vector<std::pair<unsigned long long, float>>> some(turn);
    for (int from = 0; from < items; from += turn) {
      if (o.look)
        o.look();
      each(std::min(turn, items - from), [&](int64_t at) {
        static thread_local Round round;
        round.a = -1; // that was another solver's, perhaps
        auto &mine = some[at];
        mine.clear();
        auto look = [&](Pair p) {
          const Near rest = nearest(p, still.data());
          const double d = rest.d;
          if (letGo(p, rest))
            mine.push_back({nameOf(p.v, p.edges), 0});
          else if (crowded(p, d, round))
            mine.push_back({nameOf(p.v, p.edges), float(.8 * d)});
        };
        if (int i = from + at; i < c) {
          if (!(half[i] > 0)) // in a solid
            return;
          Box b;
          b.add(still[i]), b.grow(4 * half[i]);
          faceTree[0].walk(b, [&](int f) {
            auto &t = face[f];
            if (t[0] != i && t[1] != i && t[2] != i && !pointPasses(i, f))
              look({{i, t[0], t[1], t[2]}, false, 0, reach(i, t[0])});
          });
        } else {
          const int e = i - c;
          Box b = eb[e];
          b.grow(4 * half[edge[e][0]]);
          edgeTree[0].walk(b, [&](int f) {
            auto a = edge[e], q = edge[f];
            if (f > e && a[0] != q[0] && a[0] != q[1] && a[1] != q[0] && a[1] != q[1] && !edgePasses(e, f))
              look({{a[0], a[1], q[0], q[1]}, true, 0, reach(a[0], q[0])});
          });
        }
      });
      for (int k = 0; k < std::min(turn, items - from); k++)
        close.insert(close.end(), some[k].begin(), some[k].end());
      if (close.size() > INT_MAX / 4)
        throw std::runtime_error("not enough memory on the card for cloth that is so much thicker than its triangles are wide");
    }
    giveSolids();
    on.hashSize = close.size() * 2;
    std::vector<unsigned long long> key(on.hashSize);
    std::vector<float> least_(on.hashSize);
    for (auto &[k, d] : close) {
      unsigned at = unsigned(k) % on.hashSize;
      while (key[at])
        at = (at + 1) % on.hashSize;
      key[at] = k, least_[at] = d;
    }
    give(on.hkey, key), give(on.hreach, least_);
  }
  // Entries of the matrix that cloth needs. Solids have theirs by cubes and only their own block here.
  // The corners at each point in their order around it.
  std::vector<int> fans() const {
    std::vector<int> out;
    for (int i = 0; i < c; i++) {
      const int *at = corner.col.data() + corner.start[i], m = corner.start[i + 1] - corner.start[i];
      auto side = [&](int k, int far) { return s.sheet[at[k] / 4][(at[k] % 4 + far) % 3]; };
      std::vector<int> after(m, -1), order;
      std::vector<char> led(m), had(m);
      for (int a = 0; a < m; a++)
        for (int b = 0; b < m; b++)
          if (a != b && after[a] < 0 && !led[b] && side(a, 2) == side(b, 1))
            after[a] = b, led[b] = 1;
      for (int round = 0; round < 2; round++) // open ones from their border, then the closed ones
        for (int a = 0; a < m; a++)
          for (int k = round || !led[a] ? a : -1; k >= 0 && !had[k]; k = after[k])
            order.push_back(k), had[k] = 1;
      std::vector<int> place(m);
      for (int k = 0; k < m; k++)
        place[order[k]] = k;
      std::vector<char> known(m);
      std::vector<int> next(m, -1);
      for (int k = 0; k < m; k++) // eight at a time know of each other
        if (int b = after[order[k]]; b >= 0 && place[b] / 8 == k / 8)
          next[k] = place[b] % 8, known[place[b]] = 1;
      for (int k = 0; k < m; k++) {
        int a = at[order[k]];
        out.push_back((a / 4) << 7 | std::max(0, next[k]) << 4 | (next[k] >= 0) << 3 | !known[k] << 2 | a % 4);
      }
    }
    return out;
  }
  std::pair<std::vector<int>, std::vector<int>> threads() const {
    std::vector<int> start{0}, col;
    for (int i = 0; i < c; i++) {
      if (corner.start[i] == corner.start[i + 1])
        col.push_back(i);
      else
        col.insert(col.end(), mesh.col.begin() + mesh.start[i], mesh.col.begin() + mesh.start[i + 1]);
      start.push_back(col.size());
    }
    return {start, col};
  }
  void giveSolids() {
    std::vector<float> rated;
    for (int i = 0; i < c; i++)
      rated.push_back(inside.none() ? mass[i] : std::max(mass[i], std::max(laden[i] * point[i], inside.whole(i))));
    give(on.laden, std::vector<float>(laden.begin(), laden.end())), give(on.rated, rated);
    std::vector<float> bears(c);
    for (int i = 0; i < c; i++)
      bears[i] = inside.firm(i) > 0 ? std::max(3e5, 30 * inside.firm(i)) : 0;
    give(on.bears, bears);
    if (woven.empty())
      on.woven = 0;
    else
      give(on.woven, woven);
    on.cells = s.cells.size(), on.hangs = s.hangs.size(), on.worn = c, on.exact = s.exact;
    if (!on.cells)
      return;
    // The empty part against bending, by xy, yz, zx and xyz (coordinates from -1 to 1): sum over the eighths of what each lacks times
    // the slopes there, less those that the matter has on the whole. By corners, whose signs give eight times those numbers. The upper half of it.
    auto bends = [](const Scene::Cell &k, double firm, double all) {
      auto slopes = [&](double x, double y, double z) { return std::array<V3, 4>{V3{y, x, 0}, {0, z, y}, {z, 0, x}, {y * z, x * z, x * y}}; };
      std::array<V3, 4> mean{};
      for (auto &p : k.place)
        for (int j = 0; j < 4; j++)
          mean[j] += slopes(2 * p.at[0] - 1, 2 * p.at[1] - 1, 2 * p.at[2] - 1)[j] * (p.volume / all);
      double a[4][4]{};
      for (int q = 0; q < 8; q++) {
        auto z = slopes(q & 1 ? .5 : -.5, q & 2 ? .5 : -.5, q & 4 ? .5 : -.5);
        double w = firm * std::max(0., k.size * k.size * k.size / 8 - k.place[q].volume) * 4 / (k.size * k.size) / 64;
        for (int i = 0; i < 4; i++)
          for (int j = 0; j < 4; j++)
            a[i][j] += w * dot(z[i] - mean[i], z[j] - mean[j]);
      }
      return std::array<F4, 3>{F4{float(a[0][0]), float(a[0][1]), float(a[0][2]), float(a[0][3])}, {float(a[1][1]), float(a[1][2]), float(a[1][3]), 0}, {float(a[2][2]), float(a[2][3]), float(a[3][3]), 0}};
    };
    std::vector<int> v, from(c + 1), at;
    std::vector<F4> place, law, hollow;
    std::vector<std::vector<int>> in(c);
    std::map<std::array<int, 8>, int> which;
    for (auto &k : s.cells) {
      auto &m = s.stuffs[k.stuff];
      double mu = m.young / 2 / (1 + m.poisson), lame = m.young * m.poisson / (1 + m.poisson) / (1 - 2 * m.poisson);
      double all = 0;
      bool plain = true;
      for (int q = 0; q < 8; q++) {
        auto &p = k.place[q];
        all += p.volume, plain = plain && std::abs(8 * p.volume / (k.size * k.size * k.size) - 1) < 1e-5;
        for (int a = 0; a < 3; a++)
          plain = plain && std::abs(p.at[a] - (q >> a & 1 ? .75 : .25)) < 1e-5;
      }
      law.push_back({float(mu), float(lame), float(m.damping), float((plain ? 1 : -1) / k.size)}); // less than 0: its eighths are not all full, each with its middle in the middle
      for (auto &r : bends(k, .01 * mu, all))
        hollow.push_back(r);
      which[k.corner] = law.size() - 1;
      for (int i = 0; i < 8; i++)
        in[k.corner[i]].push_back(v.size()), v.push_back(k.corner[i]), place.push_back({float(k.place[i].at[0]), float(k.place[i].at[1]), float(k.place[i].at[2]), float(k.place[i].volume)});
    }
    for (int i = 0; i < c; i++)
      at.insert(at.end(), in[i].begin(), in[i].end()), from[i + 1] = at.size();
    give(on.cellV, v), give(on.cellP, place), give(on.cellK, law), give(on.cellFrom, from), give(on.cellAt, at);
    store(on.cellF, v.size() * 2), store(on.cellOut, v.size() * 12), store(on.cellD, v.size() * 24), store(on.cellG, v.size() * 12), give(on.cellH, hollow);
    std::vector<I4> who;
    std::vector<F4> where_, share;
    std::vector<float> own(c);
    std::vector<std::vector<::Part>> feel(c);
    for (auto &k : s.hangs) {
      std::array<int, 8> corner_;
      std::copy(k.v.begin() + 3, k.v.end(), corner_.begin());
      // Weights of the corners back to the place that gave them.
      auto sum = [&](int bit) { double w = 0; for (int j = 0; j < 8; j++) if (j & bit) w -= k.w[3 + j]; return float(w); };
      who.push_back({k.v[0], k.v[1], k.v[2], which.at(corner_)});
      where_.push_back({sum(1), sum(2), sum(4), float(k.k)}), share.push_back({float(k.w[0]), float(k.w[1]), float(k.w[2]), 0});
      for (int j = 0; j < 11; j++)
        if (k.w[j] != 0)
          own[k.v[j]] += k.k * k.w[j] * k.w[j], feel[k.v[j]].push_back({int(who.size()) - 1, float(k.w[j])});
    }
    for (int i = 0; i < c; i++) // and of what the empty part of cubes holds with
      own[i] += inside.hollow(i);
    std::vector<int> start(c + 1);
    std::vector<::Part> all;
    for (int i = 0; i < c; i++)
      all.insert(all.end(), feel[i].begin(), feel[i].end()), start[i + 1] = all.size();
    // Skin hardly moves against the cubes it hangs on. So what is to be solved is how the cubes move with their skin on, and
    // the skin against them: up_ and down_. For that the skin's place as the mean of where its springs hang, and what
    // springs that this leaves under tension add to a corner's block, instead of what they add with the skin at rest.
    std::vector<std::map<int, double>> on_(c);
    std::vector<double> firm(c), dressed(c);
    auto single = [](auto &k) { return k.w[0] == 1; };
    for (auto &k : s.hangs)
      if (int i = k.v[0]; single(k) && (s.pinned.empty() || !s.pinned[i])) {
        firm[i] += k.k;
        for (int j = 3; j < 11; j++)
          if (k.w[j] != 0)
            on_[i][k.v[j]] -= k.k * k.w[j];
      }
    std::vector<std::vector<::Part>> wear(c);
    std::vector<::Part> up, down;
    std::vector<int> upFrom(c + 1), downFrom(c + 1);
    for (int i = 0; i < c; i++) {
      for (auto &[j, w] : on_[i])
        w /= firm[i], up.push_back({j, float(w)}), wear[j].push_back({i, float(w)});
      upFrom[i + 1] = up.size();
    }
    for (int i = 0; i < c; i++)
      down.insert(down.end(), wear[i].begin(), wear[i].end()), downFrom[i + 1] = down.size();
    for (auto &k : s.hangs) {
      std::map<int, double> a;
      for (int j = 3; j < 11; j++)
        a[k.v[j]] += k.w[j], dressed[k.v[j]] -= k.k * k.w[j] * k.w[j];
      for (int j = 0; j < 3; j++)
        if (k.w[j] != 0)
          for (auto &[i, w] : on_[k.v[j]])
            a[i] += k.w[j] * w;
      for (auto &[i, w] : a)
        dressed[i] += k.k * w * w;
    }
    give(on.upFrom, upFrom), give(on.wearer, up), give(on.downFrom, downFrom), give(on.wearing, down), give(on.dressed, std::vector<float>(dressed.begin(), dressed.end()));
    store(on.block0, c * 12), store(on.block1, c * 12);
    on.worn = *std::min_element(v.begin(), v.end());
    store(on.owed, size_t(c - on.worn) * 12);
    // What hangs together, by its corners: how wide is the smallest?
    std::vector<int> root(c);
    std::iota(root.begin(), root.end(), 0);
    auto top = [&](int i) {
      while (root[i] != i)
        i = root[i] = root[root[i]];
      return i;
    };
    for (size_t k = 0; k < v.size(); k++)
      root[top(v[k])] = top(v[k / 8 * 8]);
    std::map<int, Box> part;
    for (int i = on.worn; i < c; i++)
      part[top(i)].add(s.rest[i]);
    exact = 3e-6;
    for (auto &[k, b] : part)
      exact = std::min(exact, 3e-5 * std::max({b.hi.x - b.lo.x, b.hi.y - b.lo.y, b.hi.z - b.lo.z}));
    for (auto p : {&on.easeX, &on.easeR, &on.easeD})
      store(*p, size_t(on.worn) * 16);
    give(on.hangV, who), give(on.hangAt, where_), give(on.hangW, share), give(on.hung, own), give(on.hangFrom, start), give(on.hangIn, all);
    store(on.hangOut, who.size() * 12);
  }
  void giveAway() { // how far cloth stays from bodies
    if (on.apart = !s.away.empty() || !fit.empty(); !on.apart)
      return;
    std::vector<F2> far;
    for (int i = 0; i < c; i++)
      far.push_back({float(half[i] > 0 ? stays(i)[0] : 0), float(stays(i)[1] * (fit.empty() ? 1 : fit[i]))});
    give(on.away, far), on.widest = 0;
    for (F2 k : far)
      on.widest = std::max(on.widest, k.x);
  }
  void giveShape() { // whatever hangs on the body's triangles
    laidOut = face, shaped = true;
    std::vector<float> q;
    auto floats = [&](card::Ptr &p, const std::vector<double> &v) {
      give(p, std::vector<float>(v.begin(), v.end()));
    };
    std::vector<double> m = mass;
    m.resize(n);
    floats(on.mass, m), floats(on.drawn, meant), floats(on.point, point), floats(on.half, half), floats(on.edgeArea, edgeArea);
    std::vector<F3> rest;
    for (V3 p : still)
      rest.push_back(narrow(p));
    std::vector<F4> kin;
    auto word = [](int i) { return std::bit_cast<float>(i); };
    for (int i = 0; i < c; i++)
      kin.push_back({float(drag[i]), float(s.fabrics[wears[i]].grip), tabled() ? word(wears[i]) : float(s.fabrics[wears[i]].friction), word(bits(lets.point, i))});
    for (int i = c; i < n; i++)
      kin.push_back({0, float(s.grip.empty() ? s.bodyFriction : shell.at(i - c, [&](int k) { return V3{s.grip[k], 0, 0}; }).x), 0, 0});
    give(on.kin, kin), on.ghosts = !lets.point.empty();
    on.strict = std::any_of(s.between.begin(), s.between.end(), [](double k) { return k < 0; });
    if (on.ghosts) {
      std::vector<char> q(clothFaces + clothEdges);
      std::copy(lets.face.begin(), lets.face.end(), q.begin()), std::copy(lets.edge.begin(), lets.edge.end(), q.begin() + clothFaces);
      give(on.open, q);
    }
    on.ajar = s.twin.empty() ? 0 : .8 * ajar;
    if (!s.twin.empty())
      give(on.twin, s.twin);
    give(on.still, rest), give(on.face, face), give(on.edge, edge);
    std::vector<int> from(n + 1), of(3 * face.size()); // the faces around each point
    for (auto &t : face)
      for (int i : t)
        from[i + 1]++;
    for (int i = 0; i < n; i++)
      from[i + 1] += from[i];
    auto next = from;
    for (size_t t = 0; t < face.size(); t++)
      for (int i : face[t])
        of[next[i]++] = t;
    give(on.fs, from), give(on.fc, of);
    std::vector<I4> node;
    std::vector<int> up, leaf;
    const Tree *tree[] = {&faceTree[0], &faceTree[1], &edgeTree[0], &edgeTree[1]};
    int off[] = {0, clothFaces, 0, clothEdges};
    for (int k = 0; k < 4; k++) {
      int at = on.treeAt[k] = node.size();
      up.resize(at + tree[k]->node.size(), -1);
      for (auto &a : tree[k]->node) {
        int me = node.size();
        node.push_back({a.skip + at, a.item < 0 ? -1 : a.item + off[k], a.right + at, k > 1});
        if (a.item < 0)
          up[me + 1] = up[a.right + at] = me;
        else
          leaf.push_back(me);
      }
      on.treeEnd[k] = node.size();
    }
    give(on.node, node), give(on.up, up), give(on.leaf, leaf);
#ifdef __APPLE__
    std::vector<int> high(node.size()), rung;
    int top = 0;
    for (int i = node.size() - 1; i >= 0; i--) // whatever is below a node comes after it
      if (node[i].y < 0)
        top = std::max(top, high[i] = 1 + std::max(high[i + 1], high[node[i].z]));
    rungs = {0};
    for (int k = 1; k <= top; k++) {
      for (size_t i = 0; i < node.size(); i++)
        if (high[i] == k)
          rung.push_back(i);
      rungs.push_back(rung.size());
    }
    store(on.awake, size_t(n - c) * 4), give(on.rung, rung), store(on.loop, sizeof(Loop)), store(on.seen, AHEAD * sizeof(Seen));
#endif
    size_t N = n, T = node.size();
    on.n = n, on.faces = face.size(), on.edges = edge.size(), on.nodes = T, on.leaves = leaf.size();
    store(on.lo, T * 16), store(on.hi, T * 16), store(on.met, T * 4);
    for (auto p : {&on.x, &on.x0, &on.goal, &on.was, &on.origin, &on.old, &on.end, &on.slide})
      store(*p, N * 24);
    for (auto p : {&on.v, &on.yr, &on.plain, &on.slipG, &on.hereG, &on.fr0, &on.fr1})
      store(*p, N * 12);
    for (auto p : {&on.d0, &on.d, &on.ad, &on.res, &on.ap, &on.ago, &on.boxLo, &on.boxHi, &on.roomLo, &on.roomHi, &on.spot, &on.aim})
      store(*p, N * 16);
    store(on.alone, N * 16), store(on.toward, N * 16);
    for (auto p : {&on.soft, &on.full, &on.allow, &on.allowNew, &on.held, &on.kind, &on.tight, &on.tame, &on.lim, &on.cram})
      store(*p, N * 4);
    store(on.lure, c * 16), store(on.astray, N * 4);
    store(on.cnt, (N + 1) * 4), store(on.from, (N + 1) * 4), store(on.blockCount, (N / 256 + 2) * 4);
    size_t E = el.size(), C = c;
    store(on.thrust, (C + s.fabrics.size()) * 12), store(on.field, C * 12), store(on.breeze0, C * 12), store(on.breeze1, C * 12);
    for (auto p : {&on.tu, &on.tv_, &on.tq})
      store(*p, E * 16);
    store(on.tf, E * 32), store(on.packs, E * 48), store(on.near, C * 16);
    for (auto p : {&on.pull, &on.rise, &on.more, &on.eNow, &on.eStep})
      store(*p, C * 8);
    usual[0] = std::max(60ll * n, 400000ll), usual[1] = std::max(12ll * n + on.ties, 60000ll);
    // Of pairs the scenes at hand have 8 to 33 a point of the cloth's surface, a pile of 112,000 points 56, of touches up to 5.
    // Whoever needs more gets it, see below. Points of the body and those inside of solids count for nothing here.
    // A card with little left starts with less, in half of that.
    const size_t free = gpu->spare();
    const int64_t first[2] = {std::max(12ll * clothFaces, 100000ll), std::max(2ll * clothFaces, 20000ll)};
    for (int part = 1; !giveRoom(std::max<int64_t>(on.maxPairs, first[0] / part), std::max<int64_t>(on.maxTouch, first[1] / part + on.ties), part < 64 ? free / 2 : free); part *= 2)
      if (part == 64)
        throw std::runtime_error("not enough memory on the card");
  }
  int64_t usual[2]{}; // pairs and touches of a scene in which many meet
  // For so many pairs and touches with so much memory at most, anew: exactly so many, else at least. No: the card hasn't got that
  // much, or they couldn't be numbered. Then all is as it was.
  bool giveRoom(int64_t pairs, int64_t touches, size_t free = SIZE_MAX, bool anew = false) {
    const int64_t most = 1 << 28; // times four is still a number
    if (pairs > most || touches > most)
      return false;
    std::vector<std::pair<card::Ptr *, size_t>> lists;
    auto store = [&](card::Ptr &p, size_t bytes) { lists.push_back({&p, bytes}); };
    const size_t P = pairs, M = touches, I = 4 * M;
    store(on.pv, P * 16), store(on.pr, P * 16), store(on.pn, P * 16), store(on.pc, P * 4), store(on.cand, P * 4), store(on.needy, P * 4);
    for (auto p : {&on.tv, &on.tw, &on.tn, &on.tm, &on.tl, &on.ts, &on.tz, &on.tdz, &on.tforce, &on.tk0, &on.tk1, &on.easeF})
      store(*p, M * 16);
    store(on.stuckKey, 16 * M), store(on.stuckAt, 32 * M), store(on.tkey, M * 8), store(on.taken, M * 4);
    store(on.in, I * 8), store(on.loose, I * 4), store(on.sorted, I * 4), store(on.bunch0, (I / BUNCH + 1) * 12), store(on.bunch1, (I / BUNCH + 1) * 12), store(on.pick, M * 4), store(on.order, M * 4);
    size_t B = std::max<size_t>((n + M) / 32 + 2, 256);
    store(on.partA, B * 44 * 8), store(on.partC, B * 24 * 8), store(on.rz, 16), store(on.count, 52);
    size_t more = 0, less = 0;
    auto other = [&](auto &l) { size_t has = had[l.first]; return has < l.second || anew && has > l.second; };
    for (auto &l : lists)
      if (other(l))
        more += l.second, less += had[l.first];
    if (more > less && more - less > std::min(free, gpu->spare()))
      return false;
    for (auto &l : lists) // all that goes before any that comes
      if (other(l))
        gpu->free(*l.first), *l.first = 0, had[l.first] = 0;
    for (auto [p, bytes] : lists)
      this->store(*p, bytes, false);
    on.maxPairs = pairs, on.maxTouch = touches, on.maxIn = 4 * touches, on.stuckSize = 2 * touches;
    return true;
  }

  // The body as its winding numbers see it, and which places on it no cloth can be at.
  void giveWinding() {
    int m = bodyTree.node.size(), k = 0;
    V3 mid = wind.mid[0];
    std::vector<std::array<int, 2>> node;
    std::vector<F4> ball;
    std::vector<F3> area, corner_;
    for (int i = 0; i < m; i++) {
      auto &q = bodyTree.node[i];
      node.push_back({q.skip, q.item >= 0 ? k++ : -1});
      V3 e = wind.mid[i] - mid;
      ball.push_back({float(e.x), float(e.y), float(e.z), float(wind.size[i])}), area.push_back(narrow(wind.area[i]));
      if (q.item >= 0)
        for (V3 p : wind.tri[i])
          corner_.push_back(narrow(p - mid));
    }
    give(on.wnode, node), give(on.wmid, ball), give(on.warea, area), give(on.wtri, corner_);
    on.wnodes = m, on.off = 1e-3 * row, on.homesCount = std::min<int>(8, homes.size());
    for (int i = 0; i < on.homesCount; i++)
      on.homes[i] = homes[i];
  }
  void askInside(const std::vector<int> &who, const std::vector<V3> &normal) {
    std::vector<F3> a, z;
    for (int i : who)
      a.push_back(narrow(goal[i] - wind.mid[0])), z.push_back(narrow(unit(normal[i])));
    std::vector<int> yes(who.size());
    give(on.qa, a), give(on.qz, z), store(on.qs, who.size() * 4);
    gpu->constant(&on, sizeof on), gpu->run("inside", who.size(), int(who.size())), gpu->down(yes.data(), on.qs, yes.size() * 4);
    for (size_t i = 0; i < who.size(); i++)
      where[who[i]] = yes[i];
  }
  // What the kernels don't know yet. Null: they can do it.
  const char *beyond() {
    auto any = [](auto &a, double none) { return std::any_of(a.begin(), a.end(), [&](double k) { return k != none; }); };
    if (c > 1 << 20 || s.sheet.size() > 1 << 24) // as far as the numbers in `thin` and `cc` reach
      return "more than a million points of cloth";
    if (viscous)
      return "damping in the fabric";
    if (any(s.blown, 1))
      return "pressure on a part of the cloth";
    if (weighed())
      return "a filling with weight";
    return nullptr;
  }

  // Whatever goes wrong, the card is given back: after some errors nothing that lies on it can be used again.
  // The next frame starts with an empty one, from what is known here.
  Report onCard(double dt, const std::vector<V3> &target) {
    if (o.look)
      o.look();
    try {
      if (!gpu) {
        auto one = std::make_unique<card::Card>();
        one->start(o.card - 1, o.look);
        gpu = std::move(one), dealt = shaped = false;
      }
      card::Card::Turn turn(*gpu);
      if (!dealt)
        giveCloth(), dealt = true;
      return play(dt, target);
    } catch (...) {
      gpu.reset(), on = {}, had.clear(), laidOut.clear(), shaped = false;
      throw;
    }
  }

  // Cloth that starts in something comes out on the card, too. Where the cuts are and which way is out is found here, and
  // anew every eighth of the frame: no point is pulled further than a row of triangles in one of them.
  Report out(double dt, const std::vector<V3> &target) {
    auto from = x, path = goal, last = shape, mid = target;
    Report all;
    for (int k = 1; k <= 8; k++) {
      for (int i = 0; i < c + drawn; i++)
        if (i >= c || held[i] || tie[i] > 0 || yield[i] > 0) {
          V3 a = i >= c ? last[i - c] : held[i] ? from[i] : path[i];
          mid[i] = k < 8 ? a + (target[i] - a) * (k / 8.) : target[i];
        }
      Report q = onCard(dt / 8, mid);
      q.parts += all.parts, q.unfinished += all.unfinished, q.linear += all.linear, q.searches += all.searches, q.tLinear += all.tLinear;
      q.solved &= k == 1 || all.solved, q.pairs = std::max(q.pairs, all.pairs), q.contacts = std::max(q.contacts, all.contacts);
      all = q;
    }
    return all;
  }

  Report play(double dt, const std::vector<V3> &target) {
    double began = cloth::now();
    refine({target.begin() + c, target.end()}, dt);
    h = dt, r = {}, friction = smoothest();
    auto old = goal;
    x0 = x, was = goal, origin = x0;
    for (int i = 0; i < c; i++)
      if (held[i] || tie[i] > 0 || yield[i] > 0)
        goal[i] = target[i];
    // Skin that goes further than its own thickness in a step catches cloth: shorter ones then.
    double going = 0;
    for (size_t i = c; i < target.size() && !shape.empty(); i++)
      going = std::max(going, norm(target[i] - shape[i - c]));
    if (auto some = flocks(); (on.flocks = some.count))
      give(on.flock, some.of), give(on.share, some.share), store(on.herd, 72 * some.count);
    on.newly = newly;
    int parts = 8;
    while (parts < 64 && (parts < 768 * dt - 1e-6 || parts < o.steps || going > parts * skin))
      parts *= 2;
    std::vector<V3> slide(n);
    if (!s.body.empty()) {
      std::vector<V3> to(target.begin() + c, target.end());
      settle(to);
      each(n - c, [&](int64_t i) {
        V3 drift = shell.at(i, [&](int k) { return to[k] - shape[k]; });
        slide[c + i] = goal[c + i] - was[c + i] - drift, origin[c + i] += slide[c + i];
      });
      shape = to;
    }
    if (!shaped || laidOut != face)
      giveShape();
    giveAway();
    if (coming = tangled; coming)
      tangles();
    std::vector<F4> pull(c);
    std::vector<int> pass(n);
    std::map<int, int> solids; // that something is in, by small numbers
    for (int i = 0; i < c && tangled; i++)
      if (engulfed[i])
        solids.insert({engulfed[i], int(solids.size()) + 1});
    if (solids.size() >= 1 << 14)
      throw std::runtime_error("too many solids start in each other");
    auto small = [&](int k) { auto at = solids.find(k); return k && at != solids.end() ? at->second : 0; };
    for (int i = 0; i < n && tangled; i++) {
      pass[i] = loose[i] & 1 | (loose[i] & 2) << 29;
      if (i < c) {
        F3 to = narrow(lure[i] - x[0]);
        pull[i] = {to.x, to.y, to.z, float(strength[i])}, pass[i] |= (astray[i] ? 2 : 0) | (whose.empty() && matter.empty() ? 0 : small(whose.empty() ? matter[i] : whose[i]) << 2 | small(engulfed[i]) << 16);
      }
    }
    on.lured = tangled, on.breezes = tangled || s.air > 0;
    if (fasten())
      give(on.bagOf, bagOf), give(on.bagAt, bagAt);
    std::vector<F4> bags;
    for (auto &b : bag)
      bags.push_back({float(b.sign / b.unit), filled(b) ? float(b.room / b.unit) : 0, float(pressing(b) * b.unit), float((load(b).gas - pressing(b)) * b.unit)});
    give(on.bag, bags);
    std::vector<float> full(n), firm(n);
    std::vector<char> stay(n);
    std::vector<int> kind(n);
    std::vector<F3> speed(n);
    for (int i = 0; i < n; i++) {
      speed[i] = narrow(i < c ? v[i] + shifted(i) * (1 / dt) : v[i]);
      if (i < c)
        stay[i] = held[i], firm[i] = held[i] ? 0 : yield[i];
      else
        stay[i] = i < int(onPath.size()) && onPath[i], firm[i] = yield[i], kind[i] = where[i], held[i] = 0;
    }
    auto three = [](float *to, V3 a) { to[0] = a.x, to[1] = a.y, to[2] = a.z; };
    double weight = std::accumulate(mass.begin(), mass.begin() + c, 0.);
    on.frame = dt, on.clock = clock, on.slide_ = o.slip, on.start = start, on.depth = depth, on.push = o.pressure, on.strong = o.slips;
    on.pace = .05, on.quick = .05, on.carry = 1e-4, on.spare = 2e-4, on.around = 2e-4, on.fraction = .8;
    on.thrusts = std::any_of(s.loads.begin(), s.loads.end(), [](auto &k) { return norm(k.push) > 0; }) || tangled, on.fields = !field.empty(), on.flesh = o.flesh, on.crease = 1e5, on.firmness = 3e5, on.skin = skin;
    on.slipping = sqrt(1 + 1 / pow(std::max(.05, std::min(friction, slippery * (s.grip.empty() ? s.bodyFriction : *std::min_element(s.grip.begin(), s.grip.end())))), 2));
    three(on.grav, s.gravity), three(on.gust, gust), three(on.centre, x[0]);
    on.rho = s.air, on.bags = pumped() ? bag.size() : 0;
    on.weight = weight * exact * exact, on.chunk = 1, on.losing = .1;
    on.longest = FRAME / parts, on.finest = FRAME / 256, on.easy = 64, on.last = 384;
    on.brisk = 0;
    on.slack = std::any_of(yield.begin(), yield.begin() + c, [](double y) { return y > 0; });
    for (int i = 0; i < n; i++)
      if (i >= c || held[i] || tie[i] > 0 || yield[i] > 0)
        on.brisk = std::max(on.brisk, float(norm(goal[i] - was[i]) / dt));
    store(on.now, sizeof(Pace)), store(on.drift, 24), store(on.told, sizeof(Told)), store(on.meeting, 12);
    std::vector<F3> blows, falls;
    for (size_t k = 0; k < s.fabrics.size(); k++)
      blows.push_back(narrow(load(k).push));
    for (V3 a : field)
      falls.push_back(narrow(a));
#ifdef ASKED
    give(on.asked, std::vector<int>(4096));
#endif
    Told told{};
    on.filled = 0; // that was the last frame, or another scene
    [[maybe_unused]] bool ended = false;
    for (;;) {
      gpu->constant(&on, sizeof on);
      giveWide(on.old, old), giveWide(on.end, goal), giveWide(on.slide, slide), giveWide(on.x, x);
      gpu->up(on.v, speed.data(), n * 12), gpu->up(on.soft, firm.data(), n * 4);
      gpu->up(on.full, full.data(), n * 4), gpu->up(on.kind, kind.data(), n * 4), gpu->up(on.held, stay.data(), n);
      std::vector<int> knots(on.ties);
      for (size_t i = 0; i < seam.size(); i++)
        knots[i] = seam[i].knot;
      gpu->up(on.thrust + 12 * c, blows.data(), 12 * blows.size()), gpu->zero(on.meeting, 2);
      if (on.lured)
        gpu->up(on.lure, pull.data(), 16 * c), gpu->up(on.astray, pass.data(), 4 * n);
      if (on.fields)
        gpu->up(on.field, falls.data(), 12 * c);
      if (on.ties)
        gpu->up(on.knot, knots.data(), 4 * on.ties);
#ifdef __APPLE__
      try {
        told = crew();
      } catch (card::Ended &) { // once more from the start of the frame. If it is ended again that is told
        if (ended)
          throw;
        ended = true, gpu->again();
        continue;
      }
#else
      told = {}, gpu->zero(on.told, sizeof told / 4); // also what the last try ended with
      for (told.kept.off = 1; told.kept.off && !told.error;) { // each time it goes on where it left off
        gpu->launch("crew", gpu->abreast("crew", n), 256); // all blocks have to be there at once, they wait for each other
        gpu->down(&told, on.told, sizeof told);
        if (told.kept.off && o.look)
          o.look(); // stopped? Then this throws and the frame is not taken
      }
#endif
      if (told.error != 1 && told.error != 2)
        break;
      // More pairs or touches than there was room for: the frame again with more, so many were counted. Where that comes to an end,
      // or to so many that something must be flying, a step that meets too much is done in halves, and only the shortest asks for more.
      // Half as much again is for what comes next, where there is memory for it. What is needed now is had whenever it fits at all,
      // in the end by giving up what the other list has too much.
      const bool of = told.error == 2;
      const int64_t found = of ? told.touches : told.pairs;
      bool more = false;
      for (int64_t spare = found / 2; !more && spare > found / 16; spare /= 2)
        more = giveRoom(of ? on.maxPairs : found + spare, of ? found + spare : on.maxTouch);
      more = more || giveRoom(of ? on.maxPairs : found, of ? found : on.maxTouch);
      if (!more && on.filled && !giveRoom(std::max(told.pairs, 1000), std::max(told.touches, on.ties + 1000), SIZE_MAX, true))
        throw std::runtime_error("not enough memory on the card for all that comes together here");
      on.filled |= !more || found + found / 2 > 16 * usual[of];
    }
#ifdef ASKED
    std::vector<int> asked(4096);
    gpu->down(asked.data(), on.asked, 4 * asked.size());
    std::string none;
    for (size_t i = 0; i < asked.size(); i++)
      if (asked[i])
        none += " " + (i < 3000 ? std::to_string(i) : std::string("outside of ") + ((::Span *)((char *)&on + (i - 3000) * 8))->name) + " (" + std::to_string(asked[i]) + ")";
    if (!none.empty())
      throw std::runtime_error("no numbers at these lines of kernels.cu:" + none);
#endif
    if (told.error)
      throw std::runtime_error("cloth is caught where it finds no way out");
    std::vector<V3> now = takeWide(on.x);
    gpu->down(speed.data(), on.v, n * 12), gpu->down(firm.data(), on.soft, n * 4);
    if (!seam.empty()) {
      std::vector<int> knots(on.ties);
      gpu->down(knots.data(), on.knot, 4 * on.ties);
      for (size_t i = 0; i < seam.size(); i++)
        seam[i].knot = knots[i];
    }
    onPath.resize(n), gpu->down(onPath.data(), on.held, n);
    for (V3 a : now)
      if (!std::isfinite(a.x + a.y + a.z))
        throw std::runtime_error("the cloth ran away");
    x = now;
    auto before = v;
    for (int i = 0; i < n; i++)
      v[i] = {speed[i].x, speed[i].y, speed[i].z}, yield[i] = i < c ? yield[i] : firm[i];
    if (coming || rising())
      thrust.clear(), breeze.clear(), unhurried(before);
    sew(clock += dt);
    past.h = h, past.x = x0, past.v = v, past.touched = loose, past.a.clear();
    let();
    r.parts = told.parts, r.unfinished = told.unfinished, r.linear = told.its, r.pairs = told.pairs, r.contacts = told.touches - on.ties;
    r.searches = told.looks, r.tLinear = cloth::now() - began, r.gap = -1;
    r.solved = told.unfinished == 0, r.arrived = true;
    return r;
  }
