# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic, stdlib-only PGO training workload representative of Angelo's Python hot paths.

Exercises:
- Nested dict/list/tuple allocation & canonical JSON serialization (scene queries, journals, plans)
- AST parsing, bytecode compilation, marshal round-trips & class/property/method dispatch
- BLAKE2b / SHA-256 / zlib / struct binary buffer hashing & framing
- Priority-queue graph traversal (Dijkstra) & spatial-grid tuple hashing
- Heavy regex scanning (findall/finditer/search/match/sub, alternation, word boundaries, classes)
- Exception handling & generator/iterator pipelines
"""

import ast
import collections
import hashlib
import heapq
import json
import marshal
import math
import pathlib
import re
import struct
import zlib


class _ObjRecord:
    __slots__ = ("uid", "name", "coords", "flags")

    def __init__(self, uid, name, coords, flags=0):
        self.uid = uid
        self.name = name
        self.coords = coords
        self.flags = flags

    @property
    def key(self):
        return f"scn:1:{self.uid}"

    def norm2(self):
        x, y, z = self.coords
        return x * x + y * y + z * z


def _bench_scene_dicts_and_json():
    objects = {}
    records = []
    for i in range(600):
        uid = 100000 + i
        rec = _ObjRecord(uid, f"Prop_{i:04d}", (i * 0.125, -i * 0.25, (i % 17) * 0.05), i & 7)
        records.append(rec)
        fields = {
            "name": f"xxh3:{uid:032x}",
            "selection": "xxh3:00000000000000000000000000000001",
            "visibility": "xxh3:00000000000000000000000000000002",
            "collections": f"xxh3:{(uid * 31) & 0xFFFFFFFF:032x}",
            "transform": f"xxh3:{(uid * 131) & 0xFFFFFFFF:032x}",
            "geometry": f"xxh3:{(uid * 997) & 0xFFFFFFFF:032x}",
            "materials": f"xxh3:{(i % 16):032x}",
        }
        parts = ["v1", rec.key]
        for k in ("name", "selection", "visibility", "collections", "transform", "geometry", "materials"):
            parts.append(k)
            parts.append(fields[k])
        rev = hashlib.blake2b("|".join(parts).encode("utf-8"), digest_size=32).hexdigest()
        objects[rec.key] = {
            "summary": {
                "object": rec.key,
                "name": rec.name,
                "type": "MESH",
                "selected": (i & 3) == 0,
                "visible": True,
                "revision_exact": True,
                "object_revision": rev,
                "collections": [f"Col_{i % 16}"],
            },
            "fields": fields,
            "exact": True,
        }
    total_norm = sum(r.norm2() for r in records if (r.flags & 1) == 0)
    assert total_norm > 0.0
    for _ in range(4):
        blob = json.dumps(objects, sort_keys=True, separators=(",", ":")).encode("utf-8")
        comp = zlib.compress(blob, level=3)
        raw = zlib.decompress(comp)
        parsed = json.loads(raw.decode("utf-8"))
        assert len(parsed) == 600


def _bench_graph_and_spatial():
    n = 1500
    adj = [[] for _ in range(n)]
    grid = collections.defaultdict(list)
    for i in range(n):
        x = (i % 50) * 0.02
        y = (i // 50) * 0.02
        z = math.sin(x * 3.0) * math.cos(y * 3.0) * 0.1
        key = (int(math.floor(x / 0.05)), int(math.floor(y / 0.05)), int(math.floor(z / 0.05)))
        grid[key].append((i, x, y, z))
        if (i % 50) + 1 < 50:
            adj[i].append((i + 1, 0.02))
            adj[i + 1].append((i, 0.02))
        if i + 50 < n:
            adj[i].append((i + 50, 0.02))
            adj[i + 50].append((i, 0.02))
    for src in (0, 25, 749, 1499):
        dist = [1e30] * n
        dist[src] = 0.0
        pq = [(0.0, src)]
        while pq:
            d, u = heapq.heappop(pq)
            if d > dist[u]:
                continue
            for v, w in adj[u]:
                nd = d + w
                if nd < dist[v]:
                    dist[v] = nd
                    heapq.heappush(pq, (nd, v))
    hits = 0
    for gx in range(20):
        for gy in range(12):
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    hits += len(grid.get((gx + dx, gy + dy, 0), ()))
    assert hits > 0


def _bench_ast_regex_and_buffers():
    src = "\n".join(
        f"def f_{i}(a, b={i}):\n"
        f"    vals = [a + j for j in range(10) if (j & 1) == 0]\n"
        f"    return sum(vals) + (a + b) * {(i % 7) + 1}\n"
        for i in range(180)
    )
    compiled = None
    for _ in range(12):
        tree = ast.parse(src, "<pgo>", "exec")
        compiled = compile(tree, "<pgo>", "exec")
        assert compiled is not None
    raw_code = marshal.dumps(compiled)
    for _ in range(40):
        assert marshal.loads(raw_code) is not None

    # Heavy _sre training: alternation, word boundaries, findall/finditer/search/sub, char classes.
    pat_bone = re.compile(r"(?:^|[._-])(cor|helper|corrective|fan|jcm|def_cor)(?:$|[._\d-])", re.I)
    pat_policy = re.compile(
        r"\b(bpy\.data\.[a-z_]+|os\.system|subprocess\.[A-Za-z_]+|__import__|eval|exec|open)\b"
    )
    pat_kv = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([-+]?\d+(?:\.\d+)?|\"[^\"]*\")")
    pat_ws = re.compile(r"\s+")
    names = [f"def_cor_arm_{i:03d}.L" if i % 3 == 0 else f"upper_arm_{i:03d}.R" for i in range(4000)]
    matched = sum(1 for nm in names if pat_bone.search(nm))
    assert matched > 0
    haystack = (
        src + "\n# bpy.data.objects bpy.data.meshes os.system subprocess.Popen key=\"val\" count=42\n"
    ) * 16
    total_hits = 0
    for _ in range(8):
        total_hits += len(pat_policy.findall(haystack))
        total_hits += sum(1 for _m in pat_kv.finditer(haystack))
    collapsed = pat_ws.sub(" ", haystack[:16384])
    assert total_hits > 0 and len(collapsed) > 0

    # Pathlib + exception handling paths.
    paths = [pathlib.PurePosixPath(f"/opt/angelo/scripts/addons_core/angelo_agent/mod_{i}.py") for i in range(400)]
    stems = [p.stem for p in paths if p.suffix == ".py"]
    assert len(stems) == 400
    caught = 0
    table = {f"k{i}": i for i in range(200)}
    for i in range(600):
        try:
            _ = table[f"k{i}"]
        except KeyError:
            caught += 1
    assert caught == 400

    buf = bytearray(struct.pack("<3000f", *[float(i) * 0.001 for i in range(3000)]))
    for _ in range(200):
        hashlib.sha256(buf).digest()
        hashlib.blake2b(buf, digest_size=32).digest()


def main():
    for _ in range(3):
        _bench_scene_dicts_and_json()
        _bench_graph_and_spatial()
        _bench_ast_regex_and_buffers()


if __name__ == "__main__":
    main()
