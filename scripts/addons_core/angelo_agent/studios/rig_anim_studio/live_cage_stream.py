# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Pre-Subsurf Deforming Base-Cage Streaming (AGCT/AGCD v1) & Multi-Engine Geometry Cache Export."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path

import bpy
import numpy as np

from ...studio_command_palette import resolve_project_output_dir
from ...v300_path_guard import require_write_path
from .agcd_codec import (
    AGCD_VERSION,
    AGCT_VERSION,
    encode_cage_frame,
    encode_cage_topology,
    topology_crc32_arrays,
)

CAGE_STREAM_PROP = "angelo_cage_stream_v1"
_WIN_RESERVED = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})
_LIVE_STATE = {
    "handler_installed": False,
    "load_hooks_installed": False,
    "last_frame_by_scene": {},
    "sent_topo_by_client": {},  # (client_id, mesh_name) -> topo_crc
    "frames_streamed": 0,
    "suppress_depth": 0,
}


@contextmanager
def suppress_cage_stream():
    """Suppress live cage frame-change hooks during internal multi-frame baking/caching loops."""
    _LIVE_STATE["suppress_depth"] += 1
    try:
        yield
    finally:
        _LIVE_STATE["suppress_depth"] = max(0, _LIVE_STATE["suppress_depth"] - 1)


def invalidate_client_topology(client_id=None, mesh_name: str | None = None) -> int:
    """Clear cached AGCT handshake records so Blender resends topology on the next frame (after save/clear/failure)."""
    sent = _LIVE_STATE["sent_topo_by_client"]
    removed = 0
    for key in list(sent.keys()):
        cid, mnm = key
        if (client_id is None or cid == client_id) and (mesh_name is None or mnm == mesh_name):
            sent.pop(key, None)
            removed += 1
    return removed


def _safe_stem(name: str) -> str:
    stem = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in str(name or "")).strip(" .")
    if not stem or stem.upper() in _WIN_RESERVED:
        stem = f"Cage_{stem or 'Mesh'}"
    return stem


def read_cage_stream_config(scene) -> dict | None:
    if scene is None:
        return None
    raw = scene.get(CAGE_STREAM_PROP)
    if not raw:
        return None
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_cage_stream_config(scene, cfg: dict) -> None:
    scene[CAGE_STREAM_PROP] = json.dumps(cfg, separators=(",", ":"))


def extract_pre_subsurf_cage(mesh_obj, view_layer, *, pre_subsurf: bool = True, local_space: bool = False, with_topology: bool = False):
    """Evaluate deformed mesh vertices BEFORE viewport SUBSURF modifiers (restoring flags deterministically).

    Uses world space (``local_space=False``) by default for live Unreal streaming so positions match
    ``AngeloLinkGlb`` (which bakes object transforms into the preview mesh). When ``with_topology=True``,
    also extracts exact triangle indices, material IDs, and per-corner UVs for an ``AGCT`` v1 handshake packet.
    """
    if mesh_obj is None or mesh_obj.type != "MESH":
        raise ValueError("Cage extraction requires a MESH object")
    toggled = []
    if pre_subsurf:
        for mod in mesh_obj.modifiers:
            if mod.type == "SUBSURF" and mod.show_viewport:
                mod.show_viewport = False
                toggled.append(mod)
    try:
        view_layer.update()
        deps = view_layer.depsgraph
        ev = mesh_obj.evaluated_get(deps)
        em = ev.to_mesh()
        try:
            n = len(em.vertices)
            arr = np.empty((n, 3), dtype=np.float32)
            em.vertices.foreach_get("co", arr.ravel())
            if local_space:
                pts = arr
            else:
                mw = np.array(mesh_obj.matrix_world, dtype=np.float64)
                pts = ((arr.astype(np.float64) @ mw[:3, :3].T) + mw[:3, 3]).astype(np.float32)

            np_polys = len(em.polygons)
            loop_totals = np.empty(np_polys, dtype=np.int32)
            em.polygons.foreach_get("loop_total", loop_totals)
            poly_mats = np.empty(np_polys, dtype=np.int32)
            em.polygons.foreach_get("material_index", poly_mats)
            loop_verts = np.empty(len(em.loops), dtype=np.int32)
            em.loops.foreach_get("vertex_index", loop_verts)
            uv_layer = em.uv_layers.active
            all_uvs = None
            if uv_layer is not None and len(uv_layer.data) == len(em.loops):
                all_uvs = np.empty(len(em.loops) * 2, dtype=np.float32)
                uv_layer.data.foreach_get("uv", all_uvs)
                all_uvs = all_uvs.reshape((-1, 2))
            # Fold material IDs and quantized active UVs into topo CRC so UV/material edits re-send AGCT.
            import zlib as _zlib
            crc = topology_crc32_arrays(n, loop_totals, loop_verts)
            crc = _zlib.crc32(poly_mats.astype("<i4").tobytes(), crc) & 0xFFFFFFFF
            if all_uvs is not None:
                q_uv = np.rint(all_uvs * 10000.0).astype("<i4")
                crc = _zlib.crc32(q_uv.tobytes(), crc) & 0xFFFFFFFF

            topo_info = None
            if with_topology:
                em.calc_loop_triangles()
                nt = len(em.loop_triangles)
                tri_v = np.empty(nt * 3, dtype=np.int32)
                em.loop_triangles.foreach_get("vertices", tri_v)
                tri_mat = np.empty(nt, dtype=np.int32)
                em.loop_triangles.foreach_get("material_index", tri_mat)
                tri_uvs = None
                if all_uvs is not None:
                    tri_loops = np.empty(nt * 3, dtype=np.int32)
                    em.loop_triangles.foreach_get("loops", tri_loops)
                    tri_uvs = all_uvs[tri_loops].copy()
                    # Unreal uses top-left V=0; flip V = 1 - V.
                    tri_uvs[:, 1] = 1.0 - tri_uvs[:, 1]
                topo_info = {
                    "tris": tri_v.reshape((nt, 3)),
                    "mat_ids": tri_mat,
                    "uvs": tri_uvs,
                }
            return pts, n, crc, topo_info
        finally:
            ev.to_mesh_clear()
    finally:
        for mod in toggled:
            mod.show_viewport = True
        if toggled:
            view_layer.update()


def _matching_cage_clients(target_engine: str):
    """Return ``(server, asset, [(client_id, client_engine), ...])`` for editors advertising ``cage_stream``."""
    try:
        from ... import engine_link, engine_link_assets as assets
        state = engine_link._state
        session = state.get("session")
        server = state.get("server")
        if session is None or server is None:
            return None, None, []
        asset = session["asset"]
        want = str(target_engine or "UNREAL").upper()
        matched = []
        for client, info in engine_link.clients().items():
            caps = assets.capabilities(info)
            if "cage_stream" not in caps or not assets.serves(asset, info, True):
                continue
            c_eng = str(info.get("engine") or "UNREAL").upper()
            if want in ("ALL", c_eng):
                matched.append((client, c_eng))
        return server, asset, matched
    except Exception:
        return None, None, []


def build_cage_delta_packet(mesh_obj, scene, view_layer, *, engine: str = "UNREAL", subdiv_level: int = 1, pre_subsurf: bool = True, local_space: bool = False):
    """Build a wire-ready ``(header, payload)`` AGCD v1 frame for ``angelo-link/1``."""
    pts, n_verts, crc, _ = extract_pre_subsurf_cage(mesh_obj, view_layer, pre_subsurf=pre_subsurf, local_space=local_space)
    frame = int(scene.frame_current)
    eng = "UNREAL" if str(engine).upper() == "ALL" else str(engine).upper()
    payload = encode_cage_frame(
        pts, frame=frame, subdiv_level=subdiv_level, engine=eng, topology_crc=crc,
    )
    header = {
        "type": "cage_delta",
        "codec": "AGCD",
        "codec_version": AGCD_VERSION,
        "object": mesh_obj.name,
        "mesh": mesh_obj.name,
        "frame": frame,
        "vertex_count": n_verts,
        "subdiv_level": max(0, min(3, int(subdiv_level))),
        "engine": eng,
        "topo_crc": crc,
        "space": "local" if local_space else "world",
    }
    return header, payload


def push_live_cage_frame(scene, view_layer, mesh_obj, *, engine: str = "UNREAL", subdiv_level: int = 1, pre_subsurf: bool = True, force_extract: bool = False):
    """Broadcast an AGCD cage delta frame (preceded by AGCT topology handshake if needed) to listening editors."""
    server, asset, matched = _matching_cage_clients(engine)
    if not matched and not force_extract:
        return {
            "mesh": mesh_obj.name,
            "frame": int(scene.frame_current),
            "vertex_count": len(mesh_obj.data.vertices),
            "subdiv_level": max(0, min(3, int(subdiv_level))),
            "engine": str(engine).upper(),
            "topo_crc": 0,
            "payload_bytes": 0,
            "editors_reached": 0,
            "skipped_no_clients": True,
        }

    need_topo = any(
        _LIVE_STATE["sent_topo_by_client"].get((cid, mesh_obj.name)) is None
        for cid, _ in matched
    )
    pts, n_verts, crc, topo_info = extract_pre_subsurf_cage(
        mesh_obj, view_layer, pre_subsurf=pre_subsurf, local_space=False, with_topology=need_topo,
    )
    frame = int(scene.frame_current)
    sub = max(0, min(3, int(subdiv_level)))
    sent_count = 0
    last_payload_bytes = 0

    # If topology changed since last handshake on any client, re-extract topology once.
    if matched and topo_info is None and any(
        _LIVE_STATE["sent_topo_by_client"].get((cid, mesh_obj.name)) != crc
        for cid, _ in matched
    ):
        pts, n_verts, crc, topo_info = extract_pre_subsurf_cage(
            mesh_obj, view_layer, pre_subsurf=pre_subsurf, local_space=False, with_topology=True,
        )

    topo_bytes = None
    if topo_info is not None:
        topo_bytes = encode_cage_topology(
            n_verts, topo_info["tris"], topo_info["uvs"], topo_info["mat_ids"], topology_crc=crc,
        )

    payload_by_engine: dict[str, bytes] = {}
    for client, c_eng in matched:
        if _LIVE_STATE["sent_topo_by_client"].get((client, mesh_obj.name)) != crc and topo_bytes is not None:
            topo_hdr = {
                "type": "cage_topo",
                "codec": "AGCT",
                "codec_version": AGCT_VERSION,
                "asset": asset.ident,
                "object": mesh_obj.name,
                "mesh": mesh_obj.name,
                "vertex_count": n_verts,
                "topo_crc": crc,
            }
            if server.send(client, topo_hdr, topo_bytes):
                _LIVE_STATE["sent_topo_by_client"][(client, mesh_obj.name)] = crc
        payload = payload_by_engine.get(c_eng)
        if payload is None:
            payload = encode_cage_frame(pts, frame=frame, subdiv_level=sub, engine=c_eng, topology_crc=crc)
            payload_by_engine[c_eng] = payload
        wire_header = {
            "type": "cage_delta",
            "codec": "AGCD",
            "codec_version": AGCD_VERSION,
            "asset": asset.ident,
            "object": mesh_obj.name,
            "mesh": mesh_obj.name,
            "frame": frame,
            "vertex_count": n_verts,
            "subdiv_level": sub,
            "engine": c_eng,
            "topo_crc": crc,
            "space": "world",
        }
        if server.send(client, wire_header, payload):
            sent_count += 1
            last_payload_bytes = len(payload)

    if last_payload_bytes == 0 and force_extract:
        eng_one = "UNREAL" if str(engine).upper() == "ALL" else str(engine).upper()
        last_payload_bytes = len(encode_cage_frame(pts, frame=frame, subdiv_level=sub, engine=eng_one, topology_crc=crc))

    _LIVE_STATE["frames_streamed"] += 1 if sent_count > 0 else 0
    return {
        "mesh": mesh_obj.name,
        "frame": frame,
        "vertex_count": n_verts,
        "subdiv_level": sub,
        "engine": str(engine).upper(),
        "topo_crc": crc,
        "payload_bytes": last_payload_bytes,
        "editors_reached": sent_count,
    }


@bpy.app.handlers.persistent
def _on_frame_change_cage_stream(scene, _depsgraph=None):
    if _LIVE_STATE["suppress_depth"] > 0:
        return
    if hasattr(bpy.app, "is_job_running") and bpy.app.is_job_running("RENDER"):
        return
    cfg = read_cage_stream_config(scene)
    if not cfg or not cfg.get("enabled"):
        return
    if _LIVE_STATE["last_frame_by_scene"].get(scene.name) == scene.frame_current:
        return
    _LIVE_STATE["last_frame_by_scene"][scene.name] = scene.frame_current
    mo = scene.objects.get(cfg.get("target_mesh", ""))
    if mo is None or mo.type != "MESH":
        return
    vl = scene.view_layers[0] if scene.view_layers else None
    if vl is None:
        return
    try:
        push_live_cage_frame(
            scene, vl, mo,
            engine=cfg.get("engine", "UNREAL"),
            subdiv_level=int(cfg.get("subdiv_level", 1)),
            pre_subsurf=bool(cfg.get("pre_subsurf", True)),
            force_extract=False,
        )
    except Exception:
        pass


@bpy.app.handlers.persistent
def _on_load_pre_cage_stream(_dummy=None):
    _LIVE_STATE["last_frame_by_scene"].clear()
    _LIVE_STATE["sent_topo_by_client"].clear()


@bpy.app.handlers.persistent
def _on_load_post_cage_stream(_dummy=None):
    scene = getattr(bpy.context, "scene", None)
    cfg = read_cage_stream_config(scene) if scene is not None else None
    ensure_cage_stream_handler(bool(cfg and cfg.get("enabled")))


def _ensure_load_hooks():
    if not _LIVE_STATE["load_hooks_installed"]:
        if _on_load_pre_cage_stream not in bpy.app.handlers.load_pre:
            bpy.app.handlers.load_pre.append(_on_load_pre_cage_stream)
        if _on_load_post_cage_stream not in bpy.app.handlers.load_post:
            bpy.app.handlers.load_post.append(_on_load_post_cage_stream)
        _LIVE_STATE["load_hooks_installed"] = True


def ensure_cage_stream_handler(enabled: bool):
    _ensure_load_hooks()
    handlers = bpy.app.handlers.frame_change_post
    if enabled and _on_frame_change_cage_stream not in handlers:
        handlers.append(_on_frame_change_cage_stream)
        _LIVE_STATE["handler_installed"] = True
    elif not enabled and _on_frame_change_cage_stream in handlers:
        handlers.remove(_on_frame_change_cage_stream)
        _LIVE_STATE["handler_installed"] = False


def cleanup_cage_stream():
    """Remove all frame/load handlers and reset transient streaming state on addon unregister."""
    for hlist, fn in (
        (bpy.app.handlers.frame_change_post, _on_frame_change_cage_stream),
        (bpy.app.handlers.load_pre, _on_load_pre_cage_stream),
        (bpy.app.handlers.load_post, _on_load_post_cage_stream),
    ):
        while fn in hlist:
            hlist.remove(fn)
    _LIVE_STATE["handler_installed"] = False
    _LIVE_STATE["load_hooks_installed"] = False
    _LIVE_STATE["last_frame_by_scene"].clear()
    _LIVE_STATE["sent_topo_by_client"].clear()


def configure_cage_stream(scene, view_layer, mesh_obj, params: dict) -> dict:
    """Enable/update/disable live pre-Subsurf cage delta streaming."""
    prev_cfg = read_cage_stream_config(scene)
    enabled = bool(params.get("enabled", True))
    engine = str(params.get("engine", (prev_cfg or {}).get("engine", "UNREAL"))).upper()
    subdiv = max(0, min(3, int(params.get("subdiv_level", (prev_cfg or {}).get("subdiv_level", 1)))))
    pre_sub = bool(params.get("pre_subsurf", (prev_cfg or {}).get("pre_subsurf", True)))
    cfg = {
        "enabled": enabled,
        "target_mesh": mesh_obj.name if mesh_obj is not None else (prev_cfg or {}).get("target_mesh", ""),
        "engine": engine,
        "subdiv_level": subdiv,
        "pre_subsurf": pre_sub,
        "codec": "AGCD",
        "codec_version": AGCD_VERSION,
    }
    config_changed = cfg != prev_cfg
    write_cage_stream_config(scene, cfg)
    _LIVE_STATE["last_frame_by_scene"].pop(scene.name, None)
    ensure_cage_stream_handler(enabled)
    out = dict(cfg, handler_installed=_LIVE_STATE["handler_installed"], config_changed=config_changed)
    warnings: list[str] = []
    if engine in ("GODOT", "UNITY", "THREEJS"):
        warnings.append(
            f"Live cage_delta socket streaming currently targets Unreal AngeloLinkLive; "
            f"use CAGE_CACHE_EXPORT(engine={engine!r}) for portable coordinate-converted .agcd/Alembic/USD caches."
        )
    if mesh_obj is not None and bool(params.get("push_now", False)):
        pkt = push_live_cage_frame(
            scene, view_layer, mesh_obj, engine=engine, subdiv_level=subdiv, pre_subsurf=pre_sub, force_extract=True,
        )
        out["last_packet"] = pkt
        if pkt.get("editors_reached", 0) == 0:
            warnings.append("No connected Unreal editor with cage_stream capability; frame validated locally.")
    out["warnings"] = warnings
    return out


def export_cage_cache_sequence(scene, view_layer, mesh_obj, params: dict) -> dict:
    """Stream a constant-topology animated base-cage sequence to disk (.agcd + optional Alembic/USD + manifest)."""
    fs = int(params["frame_start"]) if params.get("frame_start") is not None else int(scene.frame_start)
    fe = int(params["frame_end"]) if params.get("frame_end") is not None else int(scene.frame_end)
    if fe < fs:
        raise ValueError("CAGE_CACHE_EXPORT requires frame_end >= frame_start")
    step = max(1, int(params.get("step", 1)))
    engine = str(params.get("engine", "UNREAL")).upper()
    if engine == "ALL":
        engine = "UNREAL"
    subdiv = max(0, min(3, int(params.get("subdiv_level", 1))))
    pre_sub = bool(params.get("pre_subsurf", True))
    fmt = str(params.get("export_format", "ALL")).upper()

    custom_out = str(params.get("output_dir") or "").strip()
    out_dir_str = resolve_project_output_dir(subdir="Exports/CageCache", custom_path=custom_out)
    require_write_path(out_dir_str, forbid_symlinks=True)
    out_dir = Path(out_dir_str)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_stem(mesh_obj.name)

    orig_frame = int(scene.frame_current)
    frames_written: list[int] = []
    topo_crc = None
    vcount = 0
    total_bytes = 0
    warnings: list[str] = []
    agcd_path = out_dir / f"{stem}_{engine.lower()}.agcd"
    agcd_part = out_dir / f"{stem}_{engine.lower()}.agcd.part"
    write_agcd = fmt in ("AGCD", "ALL")

    with suppress_cage_stream():
        try:
            fh = open(agcd_part, "wb") if write_agcd else None
            try:
                for f in range(fs, fe + 1, step):
                    if int(scene.frame_current) != f:
                        scene.frame_set(f)
                    pts, n, crc, _ = extract_pre_subsurf_cage(mesh_obj, view_layer, pre_subsurf=pre_sub, local_space=True)
                    if topo_crc is None:
                        topo_crc, vcount = crc, n
                    elif n != vcount or crc != topo_crc:
                        raise ValueError(f"Non-constant cage topology at frame {f} (verts {n} vs {vcount}, crc {crc} vs {topo_crc})")
                    frame_bytes = encode_cage_frame(
                        pts, frame=f, subdiv_level=subdiv, engine=engine, topology_crc=crc,
                    )
                    if fh is not None:
                        fh.write(frame_bytes)
                    frames_written.append(f)
                    total_bytes += len(frame_bytes)
            finally:
                if fh is not None:
                    fh.close()
            if write_agcd:
                os.replace(agcd_part, agcd_path)
        except Exception:
            if agcd_part.exists():
                try:
                    agcd_part.unlink()
                except OSError:
                    pass
            raise
        finally:
            if int(scene.frame_current) != orig_frame:
                scene.frame_set(orig_frame)
            view_layer.update()

    artifacts: list[str] = []
    if write_agcd:
        artifacts.append(str(agcd_path))

    # Optional Alembic (.abc) & USD (.usd) geometry cache export (pre-Subsurf cage).
    toggled = []
    prev_sel = [o for o in scene.objects if o.select_get()]
    prev_act = view_layer.objects.active
    orig_fs, orig_fe = int(scene.frame_start), int(scene.frame_end)
    if pre_sub and fmt in ("ALEMBIC", "USD", "ALL"):
        for mod in mesh_obj.modifiers:
            if mod.type == "SUBSURF" and (mod.show_viewport or mod.show_render):
                toggled.append((mod, mod.show_viewport, mod.show_render))
                mod.show_viewport = False
                mod.show_render = False
    try:
        if fmt in ("ALEMBIC", "USD", "ALL"):
            for o in prev_sel:
                o.select_set(False)
            mesh_obj.select_set(True)
            view_layer.objects.active = mesh_obj
            scene.frame_start, scene.frame_end = fs, fe
            if fmt in ("ALEMBIC", "ALL") and hasattr(bpy.ops.wm, "alembic_export"):
                abc_path = out_dir / f"{stem}_cage.abc"
                try:
                    bpy.ops.wm.alembic_export(
                        filepath=str(abc_path), start=fs, end=fe, selected=True,
                        uvs=True, normals=True, apply_subdiv=False,
                    )
                    if abc_path.is_file():
                        artifacts.append(str(abc_path))
                except Exception as exc:
                    warnings.append(f"Alembic cage export failed: {exc}")
            if fmt in ("USD", "ALL") and hasattr(bpy.ops.wm, "usd_export"):
                usd_path = out_dir / f"{stem}_cage.usd"
                try:
                    bpy.ops.wm.usd_export(
                        filepath=str(usd_path), selected_objects_only=True, export_animation=True,
                        export_uvmaps=True, export_normals=True,
                    )
                    if usd_path.is_file():
                        artifacts.append(str(usd_path))
                except Exception as exc:
                    warnings.append(f"USD cage export failed: {exc}")
    finally:
        scene.frame_start, scene.frame_end = orig_fs, orig_fe
        for mod, vp, rnd in toggled:
            mod.show_viewport = vp
            mod.show_render = rnd
        try:
            mesh_obj.select_set(False)
            for o in prev_sel:
                if o.name in scene.objects:
                    o.select_set(True)
            if prev_act is not None and prev_act.name in scene.objects:
                view_layer.objects.active = prev_act
        except Exception:
            pass
        view_layer.update()

    manifest_path = out_dir / f"{stem}_cage_manifest.json"
    manifest = {
        "schema": "angelo-cage-stream/1",
        "mesh": mesh_obj.name,
        "engine": engine,
        "subdiv_level": subdiv,
        "pre_subsurf": pre_sub,
        "frame_start": fs,
        "frame_end": fe,
        "step": step,
        "frame_count": len(frames_written),
        "vertex_count": vcount,
        "topo_crc": topo_crc,
        "fps": float(scene.render.fps) / max(1e-3, float(scene.render.fps_base)),
        "artifacts": artifacts,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    artifacts.append(str(manifest_path))
    return {
        **manifest,
        "agcd_bytes": total_bytes,
        "manifest_path": str(manifest_path),
        "warnings": warnings,
    }
