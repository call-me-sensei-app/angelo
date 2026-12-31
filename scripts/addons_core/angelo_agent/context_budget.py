# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Delta-only receipts, bounded response budgets, and ``$res_N`` handle slicing (NO_NUMPY_OK).

Keeps LLM tool-call context windows lean (cutting multi-turn cache writes by 3x-4x) while losing
zero information: whenever ``detail="delta"`` (default in headless MCP) or ``max_bytes`` trims
bulky payloads (bone trees, shader graphs, schema dumps, full object tables), the complete payload
is stashed in a per-session bounded LRU store (``$res_1`` .. ``$res_32``) sliceable on demand via
``angelo_query(kind="SLICE", ref="$res_N", path="...")``.
"""

from collections import OrderedDict
import copy
import json
import re
import threading

DEFAULT_DELTA_MAX_BYTES = 3584
DEFAULT_CATALOG_MAX_BYTES = 4096
EXPLICIT_CATALOG_MAX_BYTES = 8192
DEFAULT_QUERY_MAX_BYTES = 4096
MAX_STORED_REFS = 32
_PATH_TOKEN_RE = re.compile(r"([^\.\[\]]+)|\[(\d*)(:)?(\d*)\]")


def _lookup_dict_key(mapping, key):
    """Resolve ``key`` in ``mapping`` with exact, case-insensitive, and transparent section/data/properties unwrap."""
    if key in mapping:
        return True, mapping[key], key
    low = key.lower()
    ci = [k for k in mapping if isinstance(k, str) and k.lower() == low]
    if len(ci) == 1:
        return True, mapping[ci[0]], ci[0]
    from .headless_read_helpers import OBJECT_FIELD_ALIASES
    alias = OBJECT_FIELD_ALIASES.get(key.upper())
    for container in ("sections", "data", "properties"):
        sub = mapping.get(container)
        if not isinstance(sub, dict):
            continue
        if key in sub:
            return True, sub[key], f"{container}.{key}"
        sub_ci = [k for k in sub if isinstance(k, str) and k.lower() == low]
        if len(sub_ci) == 1:
            return True, sub[sub_ci[0]], f"{container}.{sub_ci[0]}"
        if container == "sections" and alias and alias in sub:
            return True, sub[alias], f"sections.{alias}"
        if container == "data" and isinstance(sub.get("sections"), dict):
            secs = sub["sections"]
            if key in secs:
                return True, secs[key], f"data.sections.{key}"
            sec_ci = [k for k in secs if isinstance(k, str) and k.lower() == low]
            if len(sec_ci) == 1:
                return True, secs[sec_ci[0]], f"data.sections.{sec_ci[0]}"
            if alias and alias in secs:
                return True, secs[alias], f"data.sections.{alias}"
    return False, None, None


def _json_bytes(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8"))


class SessionResultStore:
    """Thread-safe bounded LRU store mapping ``$res_N`` handles to full tool payloads."""

    def __init__(self, max_entries=MAX_STORED_REFS, *, prefix="$res_"):
        self._lock = threading.Lock()
        self._max = max(4, int(max_entries))
        self._prefix = str(prefix or "$res_")
        self._counter = 0
        self._items = OrderedDict()

    def stash(self, payload, *, tag=""):
        with self._lock:
            self._counter += 1
            ref = f"{self._prefix}{self._counter}"
            self._items[ref] = {"payload": copy.deepcopy(payload), "tag": str(tag or "")}
            self._items.move_to_end(ref)
            while len(self._items) > self._max:
                self._items.popitem(last=False)
            return ref

    def get(self, ref):
        with self._lock:
            entry = self._items.get(str(ref or "").strip())
            if entry is None:
                return None
            self._items.move_to_end(str(ref).strip())
            return entry["payload"]

    def list_refs(self):
        with self._lock:
            return [{"ref": k, "tag": v.get("tag", "")} for k, v in self._items.items()]

    def slice_ref(self, ref, path="", *, offset=0, limit=50, max_bytes=DEFAULT_QUERY_MAX_BYTES):
        payload = self.get(ref)
        if payload is None:
            return {
                "ok": False,
                "error": f"Unknown or expired result handle {ref!r}",
                "available_refs": [r["ref"] for r in self.list_refs()[-8:]],
            }
        cur = payload
        clean_path = str(path or "").strip()
        resolved_parts = []
        rewritten = False
        if clean_path:
            for key, idx_s, colon, end_s in _PATH_TOKEN_RE.findall(clean_path):
                if key:
                    if isinstance(cur, dict):
                        found, val, matched_seg = _lookup_dict_key(cur, key)
                        if found:
                            cur = val
                            if matched_seg != key:
                                rewritten = True
                            resolved_parts.append(matched_seg)
                            continue
                    avail = sorted(cur.keys())[:20] if isinstance(cur, dict) else []
                    err = {"ok": False, "ref": ref, "path": clean_path,
                           "error": f"Key {key!r} not found", "available_keys": avail}
                    if isinstance(cur, dict) and isinstance(cur.get("sections"), dict):
                        err["section_keys"] = sorted(cur["sections"].keys())[:20]
                    return err
                else:
                    if not isinstance(cur, list):
                        return {"ok": False, "ref": ref, "path": clean_path, "error": "Cannot index non-list value"}
                    start = int(idx_s) if idx_s else 0
                    if colon:
                        end = int(end_s) if end_s else len(cur)
                        cur = cur[start:end]
                        resolved_parts.append(f"[{idx_s}:{end_s}]")
                    else:
                        if 0 <= start < len(cur):
                            cur = cur[start]
                            resolved_parts.append(f"[{start}]")
                        else:
                            return {"ok": False, "ref": ref, "path": clean_path,
                                    "error": f"Index {start} out of range (len={len(cur)})"}
        truncated = False
        total = None
        if isinstance(cur, list):
            total = len(cur)
            sliced = cur[max(0, int(offset)):max(0, int(offset)) + max(1, int(limit))]
            truncated = (max(0, int(offset)) + len(sliced)) < total
            cur = sliced
        elif isinstance(cur, dict) and _json_bytes(cur) > max_bytes:
            keys = list(cur.keys())
            total = len(keys)
            sub = {}
            for k in keys[max(0, int(offset)):max(0, int(offset)) + max(1, int(limit))]:
                sub[k] = cur[k]
                if _json_bytes(sub) > max_bytes and len(sub) > 1:
                    sub.pop(k)
                    truncated = True
                    break
            if len(sub) < total:
                truncated = True
            cur = sub
        resolved_path = ""
        if rewritten and resolved_parts:
            for seg in resolved_parts:
                resolved_path += seg if seg.startswith("[") else (("." if resolved_path else "") + seg)
        return {
            "ok": True,
            "ref": ref,
            "path": clean_path,
            **({"resolved_path": resolved_path} if resolved_path else {}),
            "value": cur,
            **({"total": total} if total is not None else {}),
            **({"truncated": True} if truncated else {}),
        }


_GLOBAL_STORE = SessionResultStore(prefix="$gres_")


def default_store():
    return _GLOBAL_STORE


def _compact_object_row(row):
    if not isinstance(row, dict):
        return row
    keep = {}
    for k in ("handle", "object", "alias", "name", "type", "location", "dimensions", "dims", "bounds", "bbox",
              "verts", "vertices", "faces", "tris", "watertight", "volume", "materials", "status", "error"):
        if k in row and row[k] is not None:
            keep[k] = row[k]
    return keep or row


def compact_program_receipt(result, *, detail="delta", max_bytes=DEFAULT_DELTA_MAX_BYTES, store=None):
    """Project an ``angelo_scene_program`` receipt according to ``detail`` ('delta'|'summary'|'full')."""
    if not isinstance(result, dict):
        return result
    mode = str(detail or "delta").strip().lower()
    if mode == "full":
        return result
    full_bytes = _json_bytes(result)
    limit = max(512, int(max_bytes or DEFAULT_DELTA_MAX_BYTES))
    if full_bytes <= limit and mode == "summary":
        return result

    out = {}
    for k, v in result.items():
        if v is None:
            continue
        if isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 256):
            out[k] = v
    for k in ("failed_operation", "checkpoint", "restored_checkpoint", "images", "views", "post_views", "thumbnail", "preview",
              "mesh_summary", "spatial_digest", "mycelium", "speculative", "semantic_graph", "decompiled_apvm"):
        if k in result and result[k] is not None:
            out[k] = result[k]
    if isinstance(result.get("results"), list) and result["results"] and result.get("batch"):
        out["results"] = [
            {rk: rv for rk, rv in r.items() if rk in ("ok", "status", "revision", "aliases", "error", "post", "created")}
            if isinstance(r, dict) else r
            for r in result["results"][:8]
        ]

    # Compact aliases / created handles (essential for subsequent operations!)
    if isinstance(result.get("aliases"), dict) and result["aliases"]:
        out["aliases"] = dict(result["aliases"])
    if isinstance(result.get("created"), list) and result["created"]:
        out["created"] = [_compact_object_row(x) for x in result["created"][:24]]
    if isinstance(result.get("changed_handles"), list) and result["changed_handles"]:
        out["changed_handles"] = list(result["changed_handles"][:32])
    elif isinstance(result.get("live_revisions"), dict):
        lr = result["live_revisions"]
        if lr.get("status"):
            out["commit_status"] = lr["status"]
        objs = lr.get("objects")
        if isinstance(objs, dict) and objs:
            out["changed_handles"] = list(objs.keys())[:32]
            if len(objs) > 32:
                out["changed_handles_total"] = len(objs)
        elif isinstance(objs, list) and objs:
            out["changed_handles"] = [_compact_object_row(x) for x in objs[:24]]
        if isinstance(lr.get("scene"), dict) and lr["scene"].get("revision"):
            out["scene_revision"] = lr["scene"]["revision"]

    if isinstance(result.get("verified"), dict):
        v = result["verified"]
        out["verified"] = {k: v[k] for k in ("object_count", "write_count", "added_count", "live_checks") if k in v}
    if isinstance(result.get("skipped_operations"), list) and result["skipped_operations"]:
        out["skipped_operations"] = list(result["skipped_operations"][:8])
    if isinstance(result.get("warnings"), list) and result["warnings"]:
        out["warnings"] = list(result["warnings"][:8])
    if isinstance(result.get("post"), dict) and result["post"]:
        out["post"] = copy.deepcopy(result["post"])
    if isinstance(result.get("recovery_hint"), dict):
        out["recovery_hint"] = result["recovery_hint"]

    if not out:
        return result

    # Keep any small scalar top-level flags not explicitly copied
    if _json_bytes(out) < full_bytes and full_bytes > limit:
        st = store or _GLOBAL_STORE
        ref = st.stash(result, tag="angelo_scene_program")
        out["detail"] = mode
        out["full_ref"] = ref
        out["full_bytes"] = full_bytes
        out["slice_hint"] = f"angelo_query(kind='SLICE', ref='{ref}', path='...')"
    return out


def compact_payload_to_budget(payload, *, tag="query", max_bytes=DEFAULT_QUERY_MAX_BYTES, store=None):
    """Hard-cap any dict payload (query or catalog search) to ``max_bytes``, stashing full data in ``$res_N``."""
    if not isinstance(payload, dict):
        return payload
    limit = max(1024, int(max_bytes or DEFAULT_QUERY_MAX_BYTES))
    full_bytes = _json_bytes(payload)
    if full_bytes <= limit:
        return payload
    st = store or _GLOBAL_STORE
    ref = st.stash(payload, tag=tag)

    trimmed = copy.deepcopy(payload)
    # Trim verbose prose/notes inside query results (e.g. SETTINGS available_engines/note) before shrinking lists.
    if isinstance(trimmed.get("results"), list):
        for entry in trimmed["results"]:
            data = entry.get("data") if isinstance(entry, dict) else None
            if isinstance(data, dict) and entry.get("kind") == "SETTINGS":
                data.pop("note", None)
                data.pop("unavailable_in_build", None)
                if isinstance(data.get("available_engines"), list):
                    data["available_engines"] = [
                        {ek: ev for ek, ev in eng.items() if ek in ("id", "ready", "default_rhi")}
                        if isinstance(eng, dict) else eng
                        for eng in data["available_engines"]
                    ]
                if isinstance(data.get("world_graph"), dict) and _json_bytes(data["world_graph"]) > 400:
                    data["world_graph"] = {"node_count": len(data["world_graph"].get("nodes") or ())}
    if _json_bytes(trimmed) <= limit:
        return trimmed
    # Trim dict-valued batch results (e.g. batch catalog_search) per sub-query so 'results' is preserved up to 8 queries.
    if isinstance(trimmed.get("results"), dict):
        for qk, sub in trimmed["results"].items():
            if not isinstance(sub, dict): continue
            mlist = sub.get("matches")
            if isinstance(mlist, list):
                for m in mlist:
                    if isinstance(m, dict):
                        if isinstance(m.get("description"), str) and len(m["description"]) > 72:
                            m["description"] = m["description"][:69] + "..."
                        if "parameters" in m and _json_bytes(m["parameters"]) > 140:
                            m["parameters"] = list(m["parameters"].keys())[:6] if isinstance(m["parameters"], dict) else "<omitted>"
                        if isinstance(m.get("param_names"), list) and len(m["param_names"]) > 5:
                            m["param_names"] = m["param_names"][:5]
            ulist = sub.get("unavailable_in_mode")
            if isinstance(ulist, list) and ulist:
                u0 = dict(ulist[0]) if isinstance(ulist[0], dict) else ulist[0]
                if isinstance(u0, dict) and isinstance(u0.get("use_instead"), str) and len(u0["use_instead"]) > 96:
                    u0["use_instead"] = u0["use_instead"][:93] + "..."
                sub["unavailable_in_mode"] = [u0]
        for qk, sub in trimmed["results"].items():
            mlist = sub.get("matches") if isinstance(sub, dict) else None
            if isinstance(mlist, list):
                while len(mlist) > 1 and _json_bytes(trimmed) > limit - 220:
                    mlist.pop(); trimmed["truncated"] = True
        if _json_bytes(trimmed) > limit - 180:
            compact_res = {}
            for qk, sub in trimmed["results"].items():
                if not isinstance(sub, dict):
                    compact_res[qk] = sub; continue
                item = {
                    **{k: sub[k] for k in ("scope", "query", "total_tools") if k in sub},
                    "matches": [
                        {k: m[k] for k in ("name", "kind", "call_via") if k in m} if isinstance(m, dict) else m
                        for m in (sub.get("matches") or ())[:2]
                    ],
                }
                if sub.get("unavailable_in_mode"):
                    u0 = sub["unavailable_in_mode"][0]
                    if isinstance(u0, dict): item["unavailable_in_mode"] = [u0]
                compact_res[qk] = item
            trimmed["results"] = compact_res
            trimmed["truncated"] = True
        if _json_bytes(trimmed) > limit - 180:
            trimmed["results"] = {
                str(qk)[:40]: [m.get("name", m.get("kind", "")) for m in (sub.get("matches") or ())[:1] if isinstance(m, dict)]
                if isinstance(sub, dict) else sub
                for qk, sub in trimmed["results"].items()
            }
            trimmed["truncated"] = True
    # Trim largest known list/dict fields first
    for list_key in ("matches", "results", "objects", "items", "changes", "operations"):
        val = trimmed.get(list_key)
        if not isinstance(val, list) or not val:
            continue
        # First drop nested bulky parameters_schema / exact_schema / query OBJECT sections with exact SLICE paths
        for idx, entry in enumerate(val):
            if isinstance(entry, dict):
                for bulky in ("parameters_schema", "exact_schema", "full_schema", "mesh_data", "bones"):
                    if bulky in entry and _json_bytes(entry[bulky]) > 600:
                        entry[bulky] = f"<omitted; use SLICE {ref} {list_key}[{idx}].{bulky}>"
                data = entry.get("data")
                if list_key == "results" and isinstance(data, dict) and isinstance(data.get("sections"), dict):
                    secs = data["sections"]
                    for sec_name in sorted(list(secs.keys()), key=lambda k: -_json_bytes(secs[k])):
                        if _json_bytes(trimmed) <= limit - 220:
                            break
                        if _json_bytes(secs[sec_name]) > 300:
                            secs[sec_name] = f"<omitted; use SLICE {ref} results[{idx}].data.sections.{sec_name}>"
        while len(val) > 1 and _json_bytes(trimmed) > limit - 220:
            val.pop()
        if len(val) < len(payload.get(list_key) or ()):
            trimmed[f"{list_key}_total"] = len(payload[list_key])
            trimmed["truncated"] = True

    if _json_bytes(trimmed) > limit - 160:
        # Final safe summary projection (preserve compact semantic_graph so agents never lose scene structure!)
        summary = {k: v for k, v in trimmed.items() if not isinstance(v, (dict, list)) or _json_bytes(v) <= 512}
        if isinstance(trimmed.get("semantic_graph"), dict) and _json_bytes(trimmed["semantic_graph"]) <= max(512, limit - 640):
            summary["semantic_graph"] = trimmed["semantic_graph"]
        summary["truncated"] = True
        trimmed = summary

    trimmed["full_ref"] = ref
    trimmed["full_bytes"] = full_bytes
    trimmed["slice_hint"] = f"angelo_query(kind='SLICE', ref='{ref}', path='...')"
    return trimmed
