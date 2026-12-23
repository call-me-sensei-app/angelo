# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python security policy, budgets, and telemetry for ``angelo`` shim (NO_NUMPY_OK).

Zero ``bpy``, ``bmesh``, ``mathutils``, or ``numpy`` imports. Enforces fail-closed
action allowlisting, per-script call/op/bmesh/raw caps, non-reentrancy, and 3-lane
telemetry (``scripted-native`` vs ``raw-python``) for the in-Python transactional shim.
"""

import contextlib
import copy
import re

from .refusal_codes import RefusalError

MAX_SHIM_CALLS_PER_SCRIPT, MAX_SHIM_OPS_PER_CALL, MAX_SHIM_TOTAL_OPS_PER_SCRIPT = 16, 128, 512
MAX_SHIM_QUERIES_PER_SCRIPT, MAX_SHIM_QUERY_ITEMS_PER_CALL = 32, 16
MAX_SHIM_MEASURES_PER_SCRIPT, MAX_SHIM_MEASURE_ITEMS_PER_CALL = 32, 16
MAX_SHIM_CHECKS_PER_CALL = 32
MAX_SHIM_BMESH_COMMITS_PER_SCRIPT, MAX_SHIM_RAW_BLOCKS_PER_SCRIPT, MAX_RAW_REASON_LEN = 64, 32, 200

_MAX_PARAM_DEPTH, _MAX_PARAM_NODES = 12, 2048
_KIND_RE = re.compile(r"^[a-z][a-z0-9_]{0,127}\Z")
_ALLOWED_OP_KEYS = frozenset({"kind", "target", "parameters", "if_revision"})

SHIM_DENIED_KINDS = frozenset({
    "cad_import_ops", "usd_stage_edit", "materialx_io", "blend_append_link",
    "arch_ifc_io", "arch_2d_drawing", "arch_site_context", "deep_exr_exchange",
    "digital_asset_package", "engine_asset_link", "foliage_generate", "stylized_hair_spec",
    "blockout_video_render", "game_preflight_export", "game_cage_bake", "game_lod_impostor",
    "game_uv_kit", "hair_texture_studio", "jewelry_preflight", "scene_verify_snapshot",
    "fluid_smoke_fire_sim", "neural_deformer_ops", "deformable_physics_sim",
    "batch_pipeline_flow", "wedge_dependency_graph", "playback_cache_manage", "scene_checkpoint",
    "angelo_execute_python", "execute_python", "python_exec", "script_exec",
    "angelo_job_start", "job_start", "render_still", "render_animation", "export_file", "import_file",
})
_DENIED_KIND_PREFIXES = (
    "export_", "import_", "job_", "web_", "download_", "python_", "script_",
    "shell_", "exec_", "subprocess_", "network_", "http_",
)
_DENIED_KIND_SUFFIXES = ("_export", "_import", "_io")
_IMAGE_MANAGE_MEMORY_OPS = frozenset({"CREATE", "NEW", "GENERATE", "FILL", "RESIZE", "SET_COLORSPACE", "INSPECT"})
_DENIED_OPERATOR_PREFIXES = (
    "wm.", "script.", "preferences.", "file.", "render.", "ed.", "import_", "export_",
    "angelo.", "sound.", "asset.", "extensions.", "console.",
    "text.open", "text.save", "text.run_script",
    "image.open", "image.save", "image.reload", "image.unpack", "image.pack",
)
_DENIED_IO_PARAM_KEYS = frozenset({
    "filepath", "file_path", "filename", "output", "output_dir", "output_path",
    "export_dir", "export_path", "import_path", "stage_path", "sublayer_path",
    "payload_path", "blend_path", "library_path", "font_path", "photo_path",
    "hdri_path", "texture_path", "image_path", "cache_dir", "swatch_path",
    "contact_sheet_path", "vdb_export_path", "geojson_path", "gis_path",
    "context_path", "weights_npz_path", "base_dir", "directory", "input_files",
    "worker_server_url", "url", "uri", "endpoint", "command", "shell", "python_code", "exec_code",
})
_ALLOWED_NON_IO_PATH_KEYS = frozenset({"data_path", "property_path", "motion_path"})
_DENIED_PROPERTY_TOKENS = ("filepath", "preferences", "window_manager", "use_scripts_auto_execute", "driver")

SHIM_REF_KEYS = frozenset({
    "target", "target_a", "target_b", "pairs", "parent", "source", "sources", "cutter", "cutters",
    "surface", "armature", "other", "object", "objects", "targets", "target_object",
    "target_objects", "mirror_object", "origin", "a", "b", "host_wall", "host_object",
    "body_object", "scalp_object", "head_object", "collision_object", "collision_objects",
    "curve_object", "gem_object", "target_ring", "donor_mesh", "donor_armature", "surface_object",
    "source_object", "operand", "curve", "offset_object", "start_cap", "end_cap",
    "texture_object", "target2", "pole", "object1", "object2",
})


def _plain_str(value):
    return str.__str__(value) if isinstance(value, str) else value


def _sanitize_plain(value, depth=0):
    if depth > _MAX_PARAM_DEPTH:
        raise RefusalError("operation parameters exceed shim inspection limits", code="VALIDATION")
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, (type(None), bool, int, float)):
        return value
    if isinstance(value, dict):
        return {(_plain_str(k) if isinstance(k, str) else k): _sanitize_plain(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_plain(item, depth + 1) for item in value]
    return copy.deepcopy(value)


def _printable_str(value, label, max_len):
    if not isinstance(value, str):
        raise RefusalError("%s must be a bounded non-empty printable string" % label, code="VALIDATION")
    plain = str.__str__(value)
    if not plain.strip() or len(plain) > max_len or any(ord(c) < 32 or ord(c) == 127 for c in plain):
        raise RefusalError("%s must be a bounded non-empty printable string" % label, code="VALIDATION")
    return plain


def _has_nonempty_str(value):
    if isinstance(value, str):
        return bool(str.__str__(value).strip())
    if isinstance(value, (list, tuple)):
        return any(isinstance(x, str) and bool(str.__str__(x).strip()) for x in value)
    return False


def _scan_params_for_io(params):
    """Walk ``params`` with bounded depth/nodes and reject external I/O keys."""
    if not params:
        return None
    stack, nodes = [(params, 0)], 0
    while stack:
        current, depth = stack.pop()
        nodes += 1
        if depth > _MAX_PARAM_DEPTH or nodes > _MAX_PARAM_NODES:
            return "operation parameters exceed shim inspection limits"
        if isinstance(current, dict):
            for raw_key, value in current.items():
                key = (_plain_str(raw_key) if isinstance(raw_key, str) else str(raw_key)).lower()
                if key in _DENIED_IO_PARAM_KEYS and value not in (None, "", [], ()):
                    return "external I/O or code parameter %r is forbidden inside angelo.run" % key
                if ("filepath" in key or (key.endswith("_path") and key not in _ALLOWED_NON_IO_PATH_KEYS)) and _has_nonempty_str(value):
                    return "filesystem path parameter %r is forbidden inside angelo.run" % key
                if key == "path" and isinstance(value, str) and str.__str__(value).strip():
                    return "string filesystem 'path' parameter is forbidden inside angelo.run"
                if isinstance(value, (dict, list, tuple)):
                    stack.append((value, depth + 1))
        elif isinstance(current, (list, tuple)):
            for item in current:
                if isinstance(item, (dict, list, tuple)):
                    stack.append((item, depth + 1))
    return None


def is_shim_allowed(kind, params=None, *, allowed_kinds=None):
    """Fail-closed policy check returning ``(allowed: bool, reason: str)``."""
    if not isinstance(kind, str) or not _KIND_RE.fullmatch(kind := str.__str__(kind)):
        return False, "action kind must be a lowercase identifier string"
    if params is not None and not isinstance(params, dict):
        return False, "operation parameters must be a dict"
    if kind in SHIM_DENIED_KINDS:
        return False, "action kind %r is denied inside angelo.run (external I/O, job, or nested exec)" % kind
    if kind.startswith(_DENIED_KIND_PREFIXES) or kind.endswith(_DENIED_KIND_SUFFIXES):
        return False, "action kind %r matches a denied external-I/O or execution pattern" % kind
    if allowed_kinds is not None and kind not in allowed_kinds:
        return False, "action kind %r is not in the allowlisted native catalog" % kind
    p = params or {}
    if kind == "image_manage":
        op = p.get("operation", p.get("mode", p.get("action")))
        if not isinstance(op, str) or str.__str__(op).strip().upper() not in _IMAGE_MANAGE_MEMORY_OPS:
            return False, "image_manage disk save/load/external operations are denied inside angelo.run"
    elif kind == "operator_run":
        operator = p.get("operator")
        if not isinstance(operator, str) or not str.__str__(operator).strip():
            return False, "operator_run requires a non-empty operator identifier"
        if str.__str__(operator).strip().lower().startswith(_DENIED_OPERATOR_PREFIXES):
            return False, "operator %r is denied inside angelo.run" % str.__str__(operator)
    elif kind == "openpbr_material" and (p.get("render_swatch") or p.get("swatch_path")):
        return False, "openpbr_material disk swatch rendering is denied inside angelo.run"
    elif kind == "jewelry_setting_build" and p.get("font_path"):
        return False, "jewelry_setting_build external font loading is denied inside angelo.run"
    elif kind in {"property_set", "property_keyframe"} and isinstance(p.get("values"), dict):
        for prop_path in p["values"]:
            lp = (_plain_str(prop_path) if isinstance(prop_path, str) else str(prop_path)).lower()
            if any(tok in lp for tok in _DENIED_PROPERTY_TOKENS):
                return False, "property path %r is denied inside angelo.run" % lp
    io_reason = _scan_params_for_io(p)
    return (False, io_reason) if io_reason is not None else (True, "")


def check_shim_allowed(kind, params=None, *, allowed_kinds=None):
    """Fail-closed guard; returns ``True`` when allowed or raises ``RefusalError``."""
    plain_kind = str.__str__(kind) if isinstance(kind, str) else kind
    allowed, reason = is_shim_allowed(plain_kind, params, allowed_kinds=allowed_kinds)
    if not allowed:
        raise RefusalError(reason, code="UNSUPPORTED" if isinstance(plain_kind, str) and plain_kind in SHIM_DENIED_KINDS else "VALIDATION")
    return True


def normalize_shim_operations(ops, *, max_ops=MAX_SHIM_OPS_PER_CALL, allowed_kinds=None):
    """Validate and copy an ``angelo.run`` operations sequence; fails closed on policy violations."""
    if not isinstance(ops, (list, tuple)) or len(ops) == 0:
        raise RefusalError("operations must be a non-empty list of action dicts", code="VALIDATION")
    if len(ops) > max_ops:
        raise RefusalError("angelo.run accepts at most %d operations per call (got %d)" % (max_ops, len(ops)), code="LIMIT_EXCEEDED")
    normalized = []
    for index, raw in enumerate(ops):
        if not isinstance(raw, dict):
            raise RefusalError("operations[%d] must be a dict" % index, code="VALIDATION")
        plain_raw = {(_plain_str(k) if isinstance(k, str) else k): v for k, v in raw.items()}
        extra_keys = set(plain_raw) - _ALLOWED_OP_KEYS
        if extra_keys:
            raise RefusalError("operations[%d] has unexpected keys: %s" % (index, ", ".join(sorted(map(str, extra_keys)))), code="VALIDATION")
        if "kind" not in plain_raw:
            raise RefusalError("operations[%d] is missing required key 'kind'" % index, code="VALIDATION")
        kind, params = _plain_str(plain_raw["kind"]), ({} if plain_raw.get("parameters") is None else plain_raw["parameters"])
        if not isinstance(params, dict):
            raise RefusalError("operations[%d].parameters must be a dict" % index, code="VALIDATION")
        clean_params = _sanitize_plain(params)
        target = _printable_str(plain_raw["target"], "operations[%d].target" % index, 160) if plain_raw.get("target") is not None else None
        check_shim_allowed(kind, clean_params, allowed_kinds=allowed_kinds)
        entry = {"kind": kind, "target": target, "parameters": clean_params}
        if plain_raw.get("if_revision") is not None:
            entry["if_revision"] = _printable_str(plain_raw["if_revision"], "operations[%d].if_revision" % index, 128)
        normalized.append(entry)
    return normalized


class ShimBudget:
    """Stateful per-script budget, non-reentrancy lock, and 3-lane telemetry tracker."""

    def __init__(self, *, max_calls=MAX_SHIM_CALLS_PER_SCRIPT, max_ops_per_call=MAX_SHIM_OPS_PER_CALL,
                 max_total_ops=MAX_SHIM_TOTAL_OPS_PER_SCRIPT, max_queries=MAX_SHIM_QUERIES_PER_SCRIPT,
                 max_measures=MAX_SHIM_MEASURES_PER_SCRIPT, max_bmesh_commits=MAX_SHIM_BMESH_COMMITS_PER_SCRIPT,
                 max_raw_blocks=MAX_SHIM_RAW_BLOCKS_PER_SCRIPT):
        self.max_calls, self.max_ops_per_call, self.max_total_ops = int(max_calls), int(max_ops_per_call), int(max_total_ops)
        self.max_queries, self.max_measures = int(max_queries), int(max_measures)
        self.max_bmesh_commits, self.max_raw_blocks = int(max_bmesh_commits), int(max_raw_blocks)
        self.calls = self.ops_executed = self.dry_runs = self.queries = self.measures = 0
        self.bmesh_commits = self.raw_blocks = self._total_ops_attempted = 0
        self.kinds_used, self.raw_reasons, self._in_transaction = set(), [], False

    def lane(self):
        return "scripted-native" if (self.ops_executed > 0 or self.bmesh_commits > 0) else "raw-python"

    def check_not_reentrant(self, caller="angelo.run"):
        if self._in_transaction:
            raise RefusalError("Nested or re-entrant %s() calls are forbidden inside an active transaction" % caller, code="VALIDATION")

    @contextlib.contextmanager
    def transaction(self, operations, *, dry_run=False):
        self.check_not_reentrant("angelo.run")
        if not isinstance(operations, (list, tuple)) or len(operations) == 0:
            raise RefusalError("operations must contain at least 1 action", code="VALIDATION")
        op_count = len(operations)
        if op_count > self.max_ops_per_call:
            raise RefusalError("angelo.run call has %d operations (limit %d)" % (op_count, self.max_ops_per_call), code="LIMIT_EXCEEDED")
        if self.calls + 1 > self.max_calls:
            raise RefusalError("Per-script angelo.run call cap (%d) exceeded" % self.max_calls, code="LIMIT_EXCEEDED")
        if self._total_ops_attempted + op_count > self.max_total_ops:
            raise RefusalError("Per-script angelo.run total operation cap (%d) exceeded" % self.max_total_ops, code="LIMIT_EXCEEDED")
        kinds = [op["kind"] for op in operations if isinstance(op, dict) and isinstance(op.get("kind"), str)]
        self._in_transaction, self.calls, self._total_ops_attempted = True, self.calls + 1, self._total_ops_attempted + op_count
        if dry_run:
            self.dry_runs += 1
        try:
            yield
        except BaseException:
            raise
        else:
            if not dry_run:
                self.ops_executed += op_count
                self.kinds_used.update(kinds)
        finally:
            self._in_transaction = False

    def _record_read(self, name, item_count, max_items, current, cap):
        self.check_not_reentrant(f"angelo.{name}")
        if not isinstance(item_count, int) or isinstance(item_count, bool) or item_count < 1:
            raise RefusalError("angelo.%s requires at least 1 item" % name, code="VALIDATION")
        if item_count > max_items:
            raise RefusalError("angelo.%s accepts at most %d items per call" % (name, max_items), code="LIMIT_EXCEEDED")
        if current + 1 > cap:
            raise RefusalError("Per-script angelo.%s call cap (%d) exceeded" % (name, cap), code="LIMIT_EXCEEDED")

    def record_query(self, item_count=1):
        self._record_read("query", item_count, MAX_SHIM_QUERY_ITEMS_PER_CALL, self.queries, self.max_queries)
        self.queries += 1

    def record_measure(self, item_count=1):
        self._record_read("measure", item_count, MAX_SHIM_MEASURE_ITEMS_PER_CALL, self.measures, self.max_measures)
        self.measures += 1

    def check_bmesh_commit(self, caller="angelo.bmesh_commit"):
        self.check_not_reentrant(caller)
        if self.bmesh_commits + 1 > self.max_bmesh_commits:
            raise RefusalError("Per-script BMesh commit cap (%d) exceeded" % self.max_bmesh_commits, code="LIMIT_EXCEEDED")

    def record_bmesh_commit(self, caller="angelo.bmesh_commit"):
        self.check_bmesh_commit(caller)
        self.bmesh_commits += 1

    def record_raw_block(self, reason):
        self.check_not_reentrant("angelo.raw")
        clean = _printable_str(reason, "angelo.raw reason", MAX_RAW_REASON_LEN).strip()
        if self.raw_blocks + 1 > self.max_raw_blocks:
            raise RefusalError("Per-script angelo.raw block cap (%d) exceeded" % self.max_raw_blocks, code="LIMIT_EXCEEDED")
        self.raw_blocks += 1
        self.raw_reasons.append(clean)
        return clean

    def telemetry(self):
        return {
            "shim_calls": self.calls, "shim_ops_executed": self.ops_executed,
            "shim_kinds": sorted(self.kinds_used), "dry_runs": self.dry_runs,
            "queries": self.queries, "measures": self.measures,
            "bmesh_commits": self.bmesh_commits, "raw_blocks": self.raw_blocks,
            "raw_reasons": list(self.raw_reasons), "lane": self.lane(),
        }


def round_vec(values, precision):
    return [round(float(v), precision) + 0.0 for v in values]


def validate_read_batch(items, *, field, max_items, precision):
    if not isinstance(precision, int) or isinstance(precision, bool) or not 0 <= precision <= 8:
        raise RefusalError("precision must be an integer between 0 and 8", code="VALIDATION")
    if not isinstance(items, (list, tuple)) or not items or not all(isinstance(q, dict) for q in items):
        raise RefusalError("%s must be a non-empty list of dicts" % field, code="VALIDATION")
    if len(items) > max_items:
        raise RefusalError("angelo.%s accepts at most %d items per call" % (field, max_items), code="LIMIT_EXCEEDED")
    return precision


def format_commit_result(outcome, check_results, ops_count):
    """Normalize a backend commit receipt into the compact ``angelo.run()`` return contract."""
    created, modified = {}, []
    live_objs = (outcome.get("live_revisions") or {}).get("objects") if isinstance(outcome, dict) else None
    if isinstance(live_objs, list):
        for row in live_objs:
            if not isinstance(row, dict):
                continue
            entry = {"name": row.get("name"), "handle": row.get("handle"),
                     "revision": row.get("object_revision", row.get("revision"))}
            if row.get("role") == "CREATED":
                alias = row.get("alias")
                created[alias.lstrip("$") if isinstance(alias, str) and alias else str(entry["name"] or len(created))] = entry
            else:
                modified.append(entry)
    elif isinstance(outcome, dict):
        created = copy.deepcopy(outcome["created"]) if isinstance(outcome.get("created"), dict) else {}
        modified = copy.deepcopy(outcome["modified"]) if isinstance(outcome.get("modified"), list) else []
    live_checks = (outcome.get("verified") or {}).get("live_checks") if isinstance(outcome, dict) else None
    return {
        "ok": True, "committed": True, "created": created, "modified": modified,
        "checks": live_checks if isinstance(live_checks, list) and live_checks else check_results,
        "ops_executed": ops_count,
    }
