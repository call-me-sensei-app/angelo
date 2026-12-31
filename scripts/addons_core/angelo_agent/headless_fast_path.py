# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fast headless MCP handshake cache, host post.export/post.render, on_error recovery, and concise readiness.

Pure standard library + minimal Angelo spec modules; zero ``bpy`` and zero eager 310-action schema imports.
Cross-platform across macOS, Windows, and Linux.
"""

import copy
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

_MANIFEST_CACHE_SCHEMA = 2
_MANIFEST_CACHE_FILE = "headless_manifest_cache.json"
_MANIFEST_SOURCE_FILES = (
    "headless_mcp_contract.py",
    "headless_fast_path.py",
    "headless_zero_lifecycle.py",
    "mcp_tool_routing.py",
    "perf_flags.py",
    "studio_profiles.py",
    "query_tool_spec.py",
    "measure_tool_spec.py",
    "view_spec.py",
    "job_spec.py",
    "agent_discovery_guides.py",
    "agent_discovery_guides_v410.py",
    "action_signature_card.py",
    "action_signature_card_data.py",
    "v330_domain_nodes_scene_spec.py",
    "external_mcp_hidden_tools.py",
    "blender_release.py",
)
_MEM_MANIFEST_CACHE = {}

_ALLOWED_EXPORT_KEYS = frozenset({"output", "path", "format", "target", "selection_only", "overwrite"})
_MAX_POST_EXPORTS = 4
_ON_ERROR_MODES = frozenset({"ABORT", "COMMIT_PREFIX", "SKIP"})
_OP_INDEX_RE = re.compile(r"\boperations\[(\d+)\]")


def _manifest_fingerprint():
    from . import perf_flags
    pkg_dir = Path(__file__).resolve().parent
    h = hashlib.sha256()
    h.update(f"v{_MANIFEST_CACHE_SCHEMA}:".encode("ascii"))
    h.update(json.dumps(perf_flags.snapshot(), sort_keys=True, separators=(",", ":")).encode("ascii"))
    for name in _MANIFEST_SOURCE_FILES:
        p = pkg_dir / name
        try:
            st = p.stat()
            h.update(f"{name}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
        except OSError:
            h.update(f"{name}:missing;".encode("utf-8"))
    return h.hexdigest()[:24]


def _write_cache_atomic(cache_path, payload):
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        fd, tmp = tempfile.mkstemp(prefix=".hmc_", suffix=".tmp", dir=str(cache_path.parent))
        try:
            os.write(fd, raw)
            os.close(fd)
            fd = -1
            if os.name != "nt":
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
            os.replace(tmp, cache_path)
            tmp = None
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
    except OSError:
        pass


def load_or_build_headless_manifest(state_directory=None):
    """Return ``{'tools': [...], 'instructions': '...'}`` for ``--mode headless`` in < 5 ms via disk/mem cache."""
    fp = _manifest_fingerprint()
    cached = _MEM_MANIFEST_CACHE.get(fp)
    if cached is not None:
        return json.loads(cached)
    cache_path = (Path(state_directory) / "mcp" / _MANIFEST_CACHE_FILE) if state_directory else None
    if cache_path is not None:
        try:
            if cache_path.is_file() and not cache_path.is_symlink():
                data = json.loads(cache_path.read_text(encoding="utf-8"))
                if (isinstance(data, dict) and data.get("schema") == _MANIFEST_CACHE_SCHEMA
                        and data.get("fingerprint") == fp and isinstance(data.get("tools"), list)
                        and isinstance(data.get("instructions"), str)):
                    manifest = {"tools": data["tools"], "instructions": data["instructions"]}
                    _MEM_MANIFEST_CACHE[fp] = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))
                    return manifest
        except (OSError, ValueError):
            pass
    from . import headless_mcp_contract
    manifest = headless_mcp_contract.build_headless_manifest_standalone()
    encoded = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))
    _MEM_MANIFEST_CACHE[fp] = encoded
    if cache_path is not None:
        _write_cache_atomic(cache_path, {
            "schema": _MANIFEST_CACHE_SCHEMA,
            "fingerprint": fp,
            "tools": manifest["tools"],
            "instructions": manifest["instructions"],
        })
    return json.loads(encoded)


def _validate_one_post_export(entry, label="post.export"):
    if not isinstance(entry, dict) or not entry:
        raise ValueError(f"{label} must be a non-empty object (e.g. {{'output': 'part.glb', 'format': 'GLB'}})")
    extra = set(entry) - _ALLOWED_EXPORT_KEYS
    if extra:
        raise ValueError(f"{label} contains unsupported key(s): {sorted(extra)}")
    out = {}
    raw_out = entry.get("output") if entry.get("output") is not None else entry.get("path")
    if raw_out is not None:
        if not isinstance(raw_out, str) or not raw_out.strip():
            raise ValueError(f"{label}.output must be a non-empty relative filename")
        out["output"] = raw_out.strip()
    if "format" in entry and entry["format"] is not None:
        if not isinstance(entry["format"], str) or not entry["format"].strip():
            raise ValueError(f"{label}.format must be a non-empty format string")
        out["format"] = entry["format"].strip().upper()
    if "target" in entry and entry["target"] is not None:
        if not isinstance(entry["target"], str) or not entry["target"].strip():
            raise ValueError(f"{label}.target must be a non-empty target string")
        out["target"] = entry["target"].strip().upper()
    if "selection_only" in entry:
        if type(entry["selection_only"]) is not bool:
            raise ValueError(f"{label}.selection_only must be a boolean")
        out["selection_only"] = entry["selection_only"]
    if "overwrite" in entry:
        if type(entry["overwrite"]) is not bool:
            raise ValueError(f"{label}.overwrite must be a boolean")
        out["overwrite"] = entry["overwrite"]
    if "output" not in out and "target" not in out:
        raise ValueError(f"{label} requires 'output' (or 'target')")
    return out


def extract_host_post_actions(arguments):
    """Split host-side ``post.render/export/assert/checkpoint``, ``export_glb``/``export_path``, ``detail``, ``max_bytes``, and ``restore_checkpoint``."""
    if not isinstance(arguments, dict):
        return arguments, None
    post = arguments.get("post")
    has_host_post = isinstance(post, dict) and (
        any(k in post for k in ("render", "export", "assert", "checkpoint"))
        or ("save" in post and post.get("save") in (False, None))
    )
    has_top_exp = any(k in arguments for k in ("export_glb", "export_path"))
    has_meta = any(k in arguments for k in ("detail", "max_bytes", "restore_checkpoint"))
    if not has_host_post and not has_top_exp and not has_meta:
        return arguments, None
    if arguments.get("rollback") and (
        has_top_exp or (isinstance(post, dict) and any(k in post for k in ("render", "export", "assert", "checkpoint")))
    ):
        raise ValueError("rollback: true dry-run probes cannot include post.render/export/assert/checkpoint or export_glb/export_path")
    host_post = {}
    clean_args = dict(arguments)
    for meta_k in ("detail", "max_bytes", "restore_checkpoint"):
        if meta_k in clean_args:
            host_post[meta_k] = clean_args.pop(meta_k)
    top_exports = []
    for top_k, top_fmt in (("export_glb", "GLB"), ("export_path", "AUTO")):
        if top_k in clean_args and (raw_ep := clean_args.pop(top_k)) is not None:
            if not isinstance(raw_ep, str) or not raw_ep.strip():
                raise ValueError(f"{top_k} must be a non-empty output filename")
            top_exports.append(_validate_one_post_export({"output": raw_ep.strip(), "format": top_fmt, "overwrite": True}, top_k))
    if isinstance(clean_args.get("post"), dict):
        clean_post = dict(clean_args["post"])
        if "save" in clean_post and clean_post.get("save") in (False, None): clean_post.pop("save", None)
        if "render" in clean_post:
            from . import headless_zero_lifecycle as _hzl
            host_post["render"], host_post["render_was_list"] = _hzl.normalize_post_renders(clean_post.pop("render"))
        if "export" in clean_post:
            raw_exp = clean_post.pop("export")
            if isinstance(raw_exp, list):
                if not (1 <= len(raw_exp) <= _MAX_POST_EXPORTS):
                    raise ValueError(f"post.export list must contain 1-{_MAX_POST_EXPORTS} export specs")
                host_post["export"], host_post["export_was_list"] = [_validate_one_post_export(e, f"post.export[{i}]") for i, e in enumerate(raw_exp)], True
            else:
                host_post["export"], host_post["export_was_list"] = [_validate_one_post_export(raw_exp, "post.export")], False
        if "assert" in clean_post:
            from . import scene_assertions; host_post["assert"] = scene_assertions.validate_assertions(clean_post.pop("assert"))
        if "checkpoint" in clean_post:
            from . import scene_diff_checkpoints; host_post["checkpoint"] = scene_diff_checkpoints.validate_checkpoint_name(clean_post.pop("checkpoint"))
        if clean_post: clean_args["post"] = clean_post
        else: clean_args.pop("post", None)
    if top_exports:
        merged_exp = list(host_post.get("export") or ()) + top_exports
        if len(merged_exp) > _MAX_POST_EXPORTS: raise ValueError(f"Combined export specs exceed limit ({_MAX_POST_EXPORTS})")
        host_post["export"], host_post["export_was_list"] = merged_exp, (bool(host_post.get("export_was_list")) or len(merged_exp) > 1)
    return clean_args, host_post


def merge_host_post_actions(session, result, host_post):
    """Run host-side ``post.assert/checkpoint/export/render`` and apply context budget compaction."""
    if not isinstance(host_post, dict) or not isinstance(result, dict):
        return result
    from . import context_budget, headless_worker_helpers as hwh
    if "assert" in host_post:
        post_dict = dict(result.get("post") or {"ok": True, "completed": []})
        acode, amsg, ares = session.client.call("angelo_query", {"queries": [{"kind": "ASSERTIONS", "checks": host_post["assert"]}]})
        q_items = (ares or {}).get("results") if isinstance(ares, dict) else None
        a_data = (q_items[0].get("data") if isinstance(q_items, list) and q_items else None) or {"ok": False, "error": amsg}
        post_dict["assert"] = a_data
        if acode == "ok" and isinstance(a_data, dict) and a_data.get("ok"):
            post_dict["completed"] = list(post_dict.get("completed") or ()) + ["assert"]
        else:
            post_dict.update(ok=False, failed_step="assert")
        result = dict(result, post=post_dict)
    if "checkpoint" in host_post:
        post_dict = dict(result.get("post") or {"ok": True, "completed": []})
        ccode, cmsg, cres = session.client.call("angelo_query", {"queries": [{"kind": "SCENE_DIFF", "against": f"__save__:{host_post['checkpoint']}"}]})
        q_items = (cres or {}).get("results") if isinstance(cres, dict) else None
        c_data = (q_items[0].get("data") if isinstance(q_items, list) and q_items else None) or {"ok": False, "error": cmsg}
        post_dict["checkpoint"] = c_data
        if ccode == "ok" and isinstance(c_data, dict) and c_data.get("ok"):
            post_dict["completed"] = list(post_dict.get("completed") or ()) + ["checkpoint"]
        result = dict(result, post=post_dict)
    if "export" in host_post:
        post_dict = dict(result.get("post") or {"ok": True, "completed": []})
        exported_receipts, failed_msg = [], None
        for spec in host_post["export"]:
            e_env = session.export_file(
                target=spec.get("target"), export_format=spec.get("format", "AUTO"), output=spec.get("output"),
                selection_only=bool(spec.get("selection_only", False)), overwrite=bool(spec.get("overwrite", True)),
            )
            e_res = e_env.get("result") if isinstance(e_env, dict) else None
            if isinstance(e_env, dict) and e_env.get("code") == "ok" and isinstance(e_res, dict):
                exported_receipts.append(e_res)
            else:
                failed_msg = (e_env or {}).get("message") or "post.export failed"
                break
        if failed_msg is None:
            post_dict["export"] = exported_receipts if host_post.get("export_was_list") else exported_receipts[0]
            post_dict["completed"] = list(post_dict.get("completed") or ()) + ["export"]
        else:
            if exported_receipts: post_dict["export"] = exported_receipts
            post_dict.update(ok=False, failed_step="export", error=failed_msg)
        result = dict(result, post=post_dict)
    if "render" in host_post:
        from . import headless_zero_lifecycle as _hzl
        shots = host_post["render"] if isinstance(host_post["render"], list) else [host_post["render"]]
        result = _hzl.run_post_render_batch(
            session, result, shots, was_list=bool(host_post.get("render_was_list")),
        )
    if "detail" in host_post or "max_bytes" in host_post:
        store = getattr(session, "_result_store", None) or context_budget.default_store()
        result = context_budget.compact_program_receipt(
            result, detail=host_post.get("detail", "delta"),
            max_bytes=host_post.get("max_bytes", context_budget.DEFAULT_DELTA_MAX_BYTES), store=store,
        )
    return result


def _extract_failed_op_indices(message, result):
    indices = []
    if isinstance(result, dict):
        for key in ("operation_index", "failed_operation_index"):
            v = result.get(key)
            if type(v) is int and v >= 0 and v not in indices:
                indices.append(v)
        for err in result.get("errors") or ():
            if isinstance(err, dict):
                v = err.get("operation_index") if type(err.get("operation_index")) is int else err.get("index")
                if type(v) is int and v >= 0 and v not in indices:
                    indices.append(v)
                for m in _OP_INDEX_RE.finditer(str(err.get("error") or err.get("message") or "")):
                    idx = int(m.group(1))
                    if idx not in indices:
                        indices.append(idx)
    for m in _OP_INDEX_RE.finditer(str(message or "")):
        idx = int(m.group(1))
        if idx not in indices:
            indices.append(idx)
    return sorted(indices)


def _op_created_aliases(op):
    found = set()
    if not isinstance(op, dict):
        return found
    params = op.get("parameters")
    if isinstance(params, dict):
        for k in ("alias", "camera_alias"):
            v = params.get(k)
            if isinstance(v, str) and v.strip():
                found.add(v.strip() if v.strip().startswith("$") else "$" + v.strip())
        for part in params.get("parts") or ():
            if isinstance(part, dict) and isinstance(part.get("alias"), str) and part["alias"].strip():
                v = part["alias"].strip()
                found.add(v if v.startswith("$") else "$" + v)
    return found


def _op_mentions_aliases(node, dropped_aliases):
    if not dropped_aliases:
        return False
    if isinstance(node, str):
        return node in dropped_aliases
    if isinstance(node, list):
        return any(_op_mentions_aliases(x, dropped_aliases) for x in node)
    if isinstance(node, dict):
        return any(k != "alias" and _op_mentions_aliases(v, dropped_aliases) for k, v in node.items())
    return False


def run_program_with_on_error(client, arguments, *, deliver_out=None, defer_save=False):
    """Execute ``angelo_scene_program`` honoring opt-in ``on_error`` ('ABORT' | 'COMMIT_PREFIX' | 'SKIP')."""
    if not isinstance(arguments, dict) or "on_error" not in arguments or "programs" in arguments:
        return client.call("angelo_scene_program", arguments, deliver_out=deliver_out, defer_save=defer_save)
    on_error = str(arguments.get("on_error") or "ABORT").strip().upper()
    if on_error not in _ON_ERROR_MODES:
        return "invalid", f"on_error must be one of {sorted(_ON_ERROR_MODES)}", {
            "tool": "angelo_scene_program", "error_code": "VALIDATION", "scene_changed": False,
        }
    clean_args = {k: v for k, v in arguments.items() if k != "on_error"}
    code, message, result = client.call("angelo_scene_program", clean_args, deliver_out=deliver_out, defer_save=defer_save)
    if code == "ok" or on_error == "ABORT":
        return code, message, result
    ops = clean_args.get("operations")
    if clean_args.get("mode", "APPLY") != "APPLY" or not isinstance(ops, list) or len(ops) <= 1:
        return code, message, result

    bad_indices = _extract_failed_op_indices(message, result)
    if not bad_indices:
        return code, message, result

    if on_error == "COMMIT_PREFIX":
        cut = bad_indices[0]
        if cut <= 0:
            return code, message, result
        prefix_args = dict(clean_args, operations=ops[:cut])
        prefix_args.pop("expected_checks", None)
        p_code, p_msg, p_res = client.call("angelo_scene_program", prefix_args, deliver_out=deliver_out, defer_save=defer_save)
        if p_code == "ok" and isinstance(p_res, dict):
            failed_op = ops[cut] if cut < len(ops) and isinstance(ops[cut], dict) else {}
            p_res = dict(
                p_res,
                status="partial_commit",
                on_error="COMMIT_PREFIX",
                committed_operations=cut,
                remaining_operations=len(ops) - cut,
                failed_operation={"index": cut, "kind": failed_op.get("kind"), "error": message},
            )
            return "ok", f"Committed {cut}/{len(ops)} operations before error at operations[{cut}]", p_res
        return code, message, result

    # SKIP mode: iteratively drop failing operations + alias-dependent cascades and commit surviving ops in 1 Undo.
    indexed = list(enumerate(ops))
    skipped = []
    cur_code, cur_msg, cur_res = code, message, result
    for _round in range(min(8, len(ops))):
        local_bad = _extract_failed_op_indices(cur_msg, cur_res)
        if not local_bad:
            break
        drop_local = {i for i in local_bad if 0 <= i < len(indexed)}
        if not drop_local:
            break
        dropped_aliases = set()
        kept = []
        for pos, (orig_idx, op) in enumerate(indexed):
            if pos in drop_local:
                dropped_aliases |= _op_created_aliases(op)
                skipped.append({
                    "index": orig_idx,
                    "kind": op.get("kind") if isinstance(op, dict) else None,
                    "error": cur_msg,
                })
            elif _op_mentions_aliases(op, dropped_aliases):
                dropped_aliases |= _op_created_aliases(op)
                skipped.append({
                    "index": orig_idx,
                    "kind": op.get("kind") if isinstance(op, dict) else None,
                    "error": "Skipped due to dependency on an earlier failed operation's $alias",
                    "cascade": True,
                })
            else:
                kept.append((orig_idx, op))
        if not kept:
            break
        indexed = kept
        retry_args = dict(clean_args, operations=[op for _, op in indexed])
        retry_args.pop("expected_checks", None)
        cur_code, cur_msg, cur_res = client.call("angelo_scene_program", retry_args, deliver_out=deliver_out, defer_save=defer_save)
        if cur_code == "ok" and isinstance(cur_res, dict):
            cur_res = dict(
                cur_res,
                status="partial_commit",
                on_error="SKIP",
                committed_operations=len(indexed),
                skipped_operations=skipped,
            )
            return "ok", f"Committed {len(indexed)}/{len(ops)} operations ({len(skipped)} skipped)", cur_res
    if isinstance(result, dict) and skipped:
        result = dict(result, skipped_operations=skipped)
    return code, message, result


def compact_readiness_snapshot(full_snap):
    """Project a full ``system_readiness.snapshot()`` dict into a crisp < 1 KB summary."""
    out = {
        "read_only": True,
        "concise": True,
        "domains": list(full_snap.get("domains") or ()),
        "verbose_hint": "Pass verbose=true on SYSTEM_READINESS for full component/backend inventory.",
    }
    if "render_backends" in full_snap:
        rb = full_snap["render_backends"]
        backends = {k: bool(v.get("kernel_ready")) for k, v in (rb.get("backends") or {}).items()}
        ur = rb.get("unreal_render") or {}
        srd = rb.get("scene_render_device") or {}
        rec_gpu = next((k.upper() for k in ("optix", "cuda", "metal", "hip", "oneapi") if backends.get(k)), "CPU")
        out["render_backends"] = {
            "platform": rb.get("platform"),
            "kernels_ready": backends,
            "recommended_cycles_device": "GPU" if rec_gpu != "CPU" else "CPU",
            "recommended_gpu_backend": rec_gpu,
            "unreal_ready": bool(ur.get("ready")),
            "active_engine": srd.get("engine"),
            "active_device": srd.get("device") or srd.get("cycles_device_type"),
        }
    if "components" in full_snap:
        comp = full_snap["components"]
        opt = comp.get("optional_backends") or {}
        out["components"] = {
            "offline": bool(comp.get("offline")),
            "locales_installed": int(comp.get("locales_installed_count", 0)),
            "missing_gpu_packs": [g["id"] for g in (comp.get("gpu_packs") or ()) if g.get("requires_user_action")],
            "native_backends": {
                k: bool(v.get("available")) for k, v in opt.items() if isinstance(v, dict)
            },
            "memory_pressure": (comp.get("memory_pressure") or {}).get("pressure", "UNKNOWN"),
        }
    if "voice" in full_snap:
        v = full_snap["voice"]
        out["voice"] = {"ready": bool(v.get("ready")), "backend": v.get("active_backend")}
    if "dictation" in full_snap:
        d = full_snap["dictation"]
        out["dictation"] = {"ready": bool(d.get("ready")), "preferred": d.get("preferred_engine")}
    if "mocap" in full_snap:
        m = full_snap["mocap"]
        out["mocap"] = {
            "webcam_ready": bool(m.get("webcam_ready")),
            "streams_ready": bool(m.get("stream_protocols_ready")),
            "video_capture_ready": bool(m.get("video_capture_ready")),
        }
    if "workspace_focus" in full_snap:
        wf = full_snap["workspace_focus"]
        out["workspace_focus"] = {"primary": wf.get("primary"), "secondary": wf.get("secondary")}
    return out


# Pure GUI-only deferred modules skipped in `--background` startup unless ANGELO_EAGER_REGISTER=1.
BG_SKIP_DEFERRED = frozenset({
    "app_notices", "about_card", "settings_import_ui", "pycache_retention", "model_catalog_sync",
    "hand_grab_ui", "face_rig_ui", "shape_key_ui", "cloth_refit_ui", "garment_draw_panel",
    "garment_fold_draw", "garment_studio_ui", "garment_tailor_seam_modal", "poly_flow_extrude", "retopo_surface_draw",
    "ref_board_overlay", "char_precision_ui", "char_conform_ui", "rig_transfer_joints_modal",
    "body_jiggle_region_modal", "rig_transfer_ui", "volume_array_ui", "shelves_migrator_ui",
    "uv_layout_ui", "loops_menu", "shape_cut_tool", "bevel_edit_tool", "detail_insert_tool",
    "decal_ui", "skeleton_check_ui", "scatter_ui", "detail_ui", "helpers_ui", "pixel_art_ui",
    "anim_layers_ui", "animator_pack_ui", "studios.motion_ref_deck.overlay",
    "ai_render_card", "bake_maps_card", "motion_card", "motion_between_card", "motion_combo_card",
    "uv_checker", "uv_inspect", "look_ui", "anime_ui", "learn_guide_presets", "sky_ui", "light_ui",
    "takes_ui", "blockout_video_ui", "mograph_fields_ui", "pro_scene_ui", "skin_voxel_ui",
    "v27_physics_ui", "v27_char_ui", "v30_fluids_ui", "v30_pipeline_ui", "agent_macro_ui",
    "server_offload_ui", "game_dev_ui", "arch_cad_ui", "openpbr_ui", "image_to_pbr_ui",
    "char_studio_ui", "hand_motion_ui", "face_eye_ui", "hair_card_studio_ui", "ref_sandbox_ui",
    "fracture_damage_ui", "surface_effects_ui", "jewelry_ui", "diagnostics_panel_ui", "scene_qa_ui",
    "studio_command_palette", "places_card", "external_pairing_ui", "light_mixer_ui", "photo_drop",
    "retopology_ui", "markup_ui", "lasso_target_select", "web_export_ui", "engine_export_ui",
    "vrm_ui", "extra_exports_ui", "blend_compact_ui", "model_import_ui", "shot_capture_ui",
    "engine_link_ui", "engine_suggest_ui", "director_select_through", "feedback_ui", "learn_ui",
    "planning_ui", "context_folder_ui", "rules_ui", "component_packs_ui", "view3d_angelo_menu",
})
