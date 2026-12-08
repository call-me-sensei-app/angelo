# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""O(1) object-handle lookup and reverse-indexed immutable query cache for ``scene_queries``.

Retains no Blender datablocks: object lookup caches only ``(epoch, scene_uid) -> {session_uid: name}``
strings (re-verifying ``session_uid`` on every hit and rebuilding on rename), and the query cache
stores serialized JSON strings alongside cloned pure-Python templates plus a ``uid -> keys`` reverse
index so depsgraph invalidation is O(|dirty| + |affected|) instead of scanning the entire cache.
"""

from collections import OrderedDict
import json

from .scene_read_values import dump as _dump, session_uid as _uid

_MAX_SCENES = 16
_MAX_ENTRIES_PER_SCENE = 20000
_INDEX_ENTRY_BYTES = 64


def clone_value(value):
    """Deep-copy a JSON-like structure, normalizing dict subclasses and tuples so callers cannot mutate cached state."""
    if isinstance(value, dict):
        return {k: clone_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clone_value(v) for v in value]
    return value


class UidObjectIndex:
    """Epoch/scene-scoped bounded ``{session_uid: object_name}`` map for ``resolve_object``."""

    def __init__(self):
        self._scenes = OrderedDict()

    def clear(self):
        self._scenes.clear()

    def _map_for(self, scope_key):
        mapping = self._scenes.get(scope_key)
        if mapping is not None:
            self._scenes.move_to_end(scope_key)
            return mapping
        mapping = OrderedDict()
        self._scenes[scope_key] = mapping
        while len(self._scenes) > _MAX_SCENES:
            self._scenes.popitem(last=False)
        return mapping

    def _remember(self, mapping, uid_int, name):
        mapping[uid_int] = name
        mapping.move_to_end(uid_int)
        while len(mapping) > _MAX_ENTRIES_PER_SCENE:
            mapping.popitem(last=False)

    def record(self, scope_key, obj):
        self._remember(self._map_for(scope_key), int(_uid(obj)), obj.name)

    def resolve(self, scope_key, scene_objects, uid_int):
        """Find object with ``session_uid == uid_int`` in ``scene_objects``, verifying identity on hit."""
        getter = getattr(scene_objects, "get", None)
        if getter is None:
            return next((o for o in scene_objects if _uid(o) == uid_int), None)
        mapping = self._map_for(scope_key)
        name = mapping.get(uid_int)
        if name is not None:
            candidate = getter(name)
            if candidate is not None and _uid(candidate) == uid_int:
                mapping.move_to_end(uid_int)
                return candidate
            mapping.pop(uid_int, None)
        # Early-exit scan: stop as soon as uid_int is located; cache only unambiguous name hits.
        for obj in scene_objects:
            obj_uid = int(_uid(obj))
            if obj_uid == uid_int:
                if getter(obj.name) == obj:
                    self._remember(mapping, obj_uid, obj.name)
                return obj
            if len(mapping) < _MAX_ENTRIES_PER_SCENE and obj_uid not in mapping:
                mapping[obj_uid] = obj.name
        return None


class QueryCache:
    """Bounded LRU cache storing one immutable JSON string per entry plus a uid reverse index."""

    def __init__(self, max_payload_bytes, max_cache_bytes):
        self.max_payload_bytes = max_payload_bytes
        self.max_cache_bytes = max_cache_bytes
        self.entries = OrderedDict()   # Exposed as scene_queries._cache (values are JSON str).
        self._sizes = {}               # key -> accounted bytes (serialized payload + reverse-index overhead)
        self._by_uid = {}              # dependency_uid -> set(keys)
        self.bytes = 0

    def clear(self):
        self.entries.clear()
        self._sizes.clear()
        self._by_uid.clear()
        self.bytes = 0

    def delete(self, key):
        payload = self.entries.pop(key, None)
        charged = self._sizes.pop(key, None)
        if payload is not None:
            self.bytes -= charged if charged is not None else len(payload.encode("utf-8"))
        deps = key[-1] if isinstance(key, tuple) and key else ()
        for uid in deps:
            bucket = self._by_uid.get(uid)
            if bucket is not None:
                bucket.discard(key)
                if not bucket:
                    del self._by_uid[uid]

    def invalidate_uids(self, dirty):
        to_delete = set()
        for uid in dirty:
            bucket = self._by_uid.get(uid)
            if bucket:
                to_delete.update(bucket)
        for key in to_delete:
            self.delete(key)

    def remember(self, key, value, counters):
        payload = _dump(value)
        payload_size = len(payload.encode("utf-8"))
        if payload_size > self.max_payload_bytes:
            return
        deps = key[-1] if isinstance(key, tuple) and key else ()
        total_size = payload_size + len(deps) * _INDEX_ENTRY_BYTES
        self.delete(key)
        self.entries[key] = payload
        self._sizes[key] = total_size
        self.bytes += total_size
        for uid in deps:
            bucket = self._by_uid.get(uid)
            if bucket is None:
                self._by_uid[uid] = {key}
            else:
                bucket.add(key)
        while self.entries and self.bytes > self.max_cache_bytes:
            oldest = next(iter(self.entries))
            self.delete(oldest)
            counters["evictions"] += 1

    def get(self, key, counters):
        payload = self.entries.get(key)
        if payload is None:
            counters["cache_misses"] += 1
            return None
        counters["cache_hits"] += 1
        self.entries.move_to_end(key)
        return json.loads(payload)
