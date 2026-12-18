# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-GUI headless Three.js browser preview exporter & local site adapter (NO_NUMPY_OK).

Works in two places without requiring any native Blender GUI window or GPU viewport:
1. Inside ``Angelo --background`` workers (``export_headless_preview``): exports the
   active scene to ``.glb`` with ``angelo_look`` (AgX tone mapping + World lighting),
   ``web_budget`` stats, ``web_compat`` findings, and framing focus.
2. Outside Blender in pure stdlib Python (``HeadlessPreviewSite`` for ``angelo-server``
   under ``/v1/preview/<token>/`` and ``LocalHeadlessPreview`` for Desktop Low-RAM
   headless mode on ``127.0.0.1``): serves Angelo's bundled offline Three.js viewer
   (``web_preview/``) with live SSE updates and strict CSP / token isolation.
"""

import base64
import hashlib
from pathlib import Path
import time
import webbrowser

from .headless_preview_site import (
    DEFAULT_PAGE_STRINGS,
    HeadlessPreviewSite,
    MAX_PREVIEW_STREAMS,
    MAX_STREAM_SECONDS,
    default_fonts as _default_fonts,
    default_wordmark as _default_wordmark,
)
from .web_preview_server import PreviewServer


def _hash_color(h, val):
    try:
        seq = tuple(float(c) for c in val)
        h.update((",".join(f"{c:.4f}" for c in seq) + ";").encode("utf-8"))
    except (TypeError, ValueError):
        h.update(f"{val!r};".encode("utf-8"))


def _hash_node_tree(h, tree):
    if tree is None:
        return
    nodes = sorted(getattr(tree, "nodes", ()), key=lambda n: getattr(n, "name", ""))
    links = getattr(tree, "links", ())
    h.update(f"nt:{len(nodes)}:{len(links)}:".encode("utf-8"))
    for node in nodes[:64]:
        h.update(f"{getattr(node, 'type', '')}:{getattr(node, 'name', '')}:".encode("utf-8"))
        for sock in getattr(node, "inputs", ())[:16]:
            if getattr(sock, "is_linked", False):
                h.update(b"L;")
                continue
            dv = getattr(sock, "default_value", None)
            if dv is None:
                continue
            if isinstance(dv, (int, float, bool, str)):
                h.update(f"{dv};".encode("utf-8"))
            else:
                _hash_color(h, dv)


def _hash_mesh_geometry(h, mesh):
    verts = getattr(mesh, "vertices", ())
    polys = getattr(mesh, "polygons", ())
    n_v, n_p = len(verts), len(polys)
    h.update(f"m:{n_v}:{n_p}:".encode("utf-8"))
    if n_v > 0:
        # Sample up to 32 deterministic vertices so vertex moves/cloth sims change the digest.
        step = max(1, n_v // 32)
        for idx in range(0, n_v, step):
            v = verts[idx]
            co = getattr(v, "co", v)
            try:
                h.update(f"{float(co[0]):.4f},{float(co[1]):.4f},{float(co[2]):.4f};".encode("utf-8"))
            except (TypeError, IndexError, ValueError):
                pass
    skeys = getattr(mesh, "shape_keys", None)
    if skeys is not None:
        for kb in getattr(skeys, "key_blocks", ())[:32]:
            h.update(f"sk:{getattr(kb, 'name', '')}:{float(getattr(kb, 'value', 0.0)):.4f};".encode("utf-8"))


def scene_preview_digest(bpy):
    """Deterministic digest of the active scene's preview-visible state (geometry, materials, lights, world)."""
    scene = bpy.context.scene
    h = hashlib.sha256()
    h.update(f"s:{scene.name}:{scene.frame_current}:".encode("utf-8"))
    cam = scene.camera
    if cam is not None:
        cam_data = getattr(cam, "data", None)
        lens = getattr(cam_data, "lens", 0.0) if cam_data is not None else 0.0
        h.update(f"c:{cam.name}:{float(lens):.2f}:".encode("utf-8"))
    vs = getattr(scene, "view_settings", None)
    if vs is not None:
        h.update(f"v:{vs.view_transform}:{vs.look}:{float(vs.exposure):.4f}:".encode("utf-8"))
    world = scene.world
    if world is not None:
        h.update(f"w:{world.name}:{int(bool(world.use_nodes))}:".encode("utf-8"))
        if hasattr(world, "color"):
            _hash_color(h, world.color)
        if world.use_nodes:
            _hash_node_tree(h, getattr(world, "node_tree", None))

    seen_mats = set()
    for obj in sorted(scene.objects, key=lambda o: o.name):
        h.update(f"vis:{obj.name}:{int(obj.hide_viewport)}:{int(obj.hide_render)};".encode("utf-8"))
        if obj.hide_viewport and obj.hide_render:
            continue
        mw = obj.matrix_world
        mat_vals = ",".join(f"{float(mw[r][c]):.4f}" for r in range(4) for c in range(4))
        h.update(f"o:{obj.name}:{obj.type}:{mat_vals};".encode("utf-8"))
        data = getattr(obj, "data", None)
        if obj.type == "MESH" and data is not None:
            _hash_mesh_geometry(h, data)
        elif obj.type == "LIGHT" and data is not None:
            h.update(f"lt:{getattr(data, 'type', '')}:{float(getattr(data, 'energy', 0.0)):.4f}:".encode("utf-8"))
            if hasattr(data, "color"):
                _hash_color(h, data.color)
        elif obj.type == "ARMATURE":
            pose = getattr(obj, "pose", None)
            if pose is not None:
                for bone in list(getattr(pose, "bones", ()))[:64]:
                    bm = getattr(bone, "matrix", None)
                    if bm is not None:
                        h.update(f"b:{bone.name}:{float(bm[0][3]):.3f},{float(bm[1][3]):.3f},{float(bm[2][3]):.3f};".encode("utf-8"))
        for slot in getattr(obj, "material_slots", ()):
            mat = getattr(slot, "material", None)
            if mat is None:
                h.update(b"mat:none;")
                continue
            h.update(f"mat:{mat.name};".encode("utf-8"))
            if mat.name not in seen_mats:
                seen_mats.add(mat.name)
                if hasattr(mat, "diffuse_color"):
                    _hash_color(h, mat.diffuse_color)
                if getattr(mat, "use_nodes", False):
                    _hash_node_tree(h, getattr(mat, "node_tree", None))
        for mod in getattr(obj, "modifiers", ()):
            h.update(
                f"mod:{getattr(mod, 'name', '')}:{getattr(mod, 'type', '')}:"
                f"{int(bool(getattr(mod, 'show_viewport', True)))}:{int(bool(getattr(mod, 'show_render', True)))};"
                .encode("utf-8")
            )
            for attr in ("levels", "render_levels", "width", "segments", "thickness", "count", "factor"):
                val = getattr(mod, attr, None)
                if isinstance(val, (int, float)):
                    h.update(f"{attr}={val:.4f};".encode("utf-8"))
    return h.hexdigest()[:24]


def focus_snapshot(bpy, limit=256):
    """Selection/active/camera names for the browser preview's Framing toolbar."""
    scene = bpy.context.scene
    layer = bpy.context.view_layer
    active = layer.objects.active
    selected = []
    if active is not None:
        try:
            if active.select_get(view_layer=layer):
                selected.append(active.name)
        except Exception:  # noqa: BLE001
            pass
    for obj in layer.objects.selected:
        if len(selected) >= limit:
            break
        if obj is not active:
            selected.append(obj.name)
    return {
        "selected": selected,
        "active": active.name if active is not None else None,
        "camera": scene.camera.name if scene.camera is not None else None,
    }


def _first_live_window(bpy):
    try:
        import angelo_live_windows as live_windows
        wm = getattr(bpy.context, "window_manager", None)
        return live_windows.first(wm) if wm is not None else None
    except Exception:  # noqa: BLE001
        return getattr(bpy.context, "window", None)


def export_headless_preview(bpy, out_glb_path, *, include_look=True, force=False, previous_state=None):
    """Export the current background scene to ``out_glb_path`` for Three.js live preview.

    Skips re-export when ``previous_state`` already holds the same scene digest and
    ``out_glb_path`` exists unless ``force=True``.
    """
    out_path = Path(out_glb_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    digest = scene_preview_digest(bpy)
    focus = focus_snapshot(bpy)
    prev = previous_state if isinstance(previous_state, dict) else {}
    if not force and prev.get("digest") == digest and out_path.is_file():
        return {
            "changed": False,
            "digest": digest,
            "version": int(prev.get("exports", 1)),
            "glb_path": str(out_path),
            "bytes": out_path.stat().st_size,
            "elapsed_ms": 0.0,
            "report": dict(prev.get("report") or {}),
            "focus": focus,
        }

    t0 = time.perf_counter()
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    window = _first_live_window(bpy)
    report = None

    if include_look and window is not None:
        try:
            from . import web_compat, web_export, web_export_spec
            raw_report = web_export.export(
                window, scene, view_layer, str(out_path),
                dict(web_export_spec.PREVIEW_REQUEST),
                require_environment=False,
                shown=prev.get("shown") if isinstance(prev.get("shown"), dict) else None,
            )
            rendered_findings = [
                web_compat.render(item, lambda s: s)
                for item in raw_report.get("findings", ())
            ]
            report = dict(raw_report)
            report["findings"] = rendered_findings
        except Exception:  # noqa: BLE001 - fall back to plain glTF export on minimal scenes
            report = None

    if report is None:
        bpy.ops.export_scene.gltf(
            filepath=str(out_path),
            export_format="GLB",
            export_yup=True,
            export_apply=True,
            export_cameras=True,
            export_lights=True,
        )
        size_b = out_path.stat().st_size if out_path.is_file() else 0
        tris = sum(
            len(o.data.polygons)
            for o in scene.objects
            if o.type == "MESH" and o.data is not None and not o.hide_render
        )
        report = {
            "budget": {
                "bytes": size_b,
                "triangles": tris,
                "draw_calls": sum(1 for o in scene.objects if o.type == "MESH" and not o.hide_render),
                "textures": {"count": len(bpy.data.images), "bytes": 0},
            },
            "findings": [],
            "settings": {
                "meshes": "NONE",
                "textures": "KEEP",
                "look": {"tone_mapping": "AgXToneMapping", "exposure": 1.0, "output": "srgb"},
                "environment": {"kind": "NONE"},
            },
        }

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    exports = int(prev.get("exports", 0)) + 1
    page_report = dict(
        report,
        status="ok",
        updated=time.time(),
        scene_version=exports,
        lang="en",
        strings=DEFAULT_PAGE_STRINGS,
        digest=digest,
    )
    if isinstance(previous_state, dict):
        previous_state["digest"] = digest
        previous_state["exports"] = exports
        previous_state["glb_path"] = str(out_path)
        previous_state["report"] = page_report
        previous_state["focus"] = focus
    return {
        "changed": True,
        "digest": digest,
        "version": exports,
        "glb_path": str(out_path),
        "bytes": out_path.stat().st_size if out_path.is_file() else 0,
        "elapsed_ms": elapsed_ms,
        "report": page_report,
        "focus": focus,
    }


class LocalHeadlessPreview:
    """Loopback Three.js live preview for Desktop Low-RAM Headless Mode (``127.0.0.1``)."""

    def __init__(self, *, extra_files=None, marks=None):
        applied_marks = {"<!--WORDMARK-->": _default_wordmark()}
        if marks:
            applied_marks.update(marks)
        self._server = PreviewServer(
            extra_files=_default_fonts() if extra_files is None else extra_files,
            marks=applied_marks,
        )
        # Headless sessions have no GUI compare loop: answer compare immediately so UI never spins forever.
        self._server.receive_compare = self._reject_compare

    def _reject_compare(self, report):
        req_id = report.get("id") if isinstance(report, dict) else None
        self._server.publish_viewport(None, {
            "ok": False,
            "request": req_id,
            "error": "Compare render is not active in headless preview",
        })

    @property
    def url(self):
        return self._server.url

    @property
    def token(self):
        return self._server.token

    @property
    def version(self):
        return self._server.version

    @property
    def closed(self):
        return self._server.closed

    def publish(self, scene_bytes, report=None, *, focus=None):
        merged = dict(report or {})
        merged.setdefault("strings", DEFAULT_PAGE_STRINGS)
        merged.setdefault("lang", "en")
        self._server.publish(scene_bytes, merged)
        if isinstance(focus, dict) and set(focus) >= {"selected", "active", "camera"}:
            self._server.publish_focus({
                "selected": [str(s) for s in (focus.get("selected") or [])],
                "active": None if focus.get("active") is None else str(focus["active"]),
                "camera": None if focus.get("camera") is None else str(focus["camera"]),
            })
        return self._server.version

    def publish_from_result(self, export_result):
        if not isinstance(export_result, dict):
            return self._server.version
        glb_bytes = None
        if export_result.get("glb_b64"):
            glb_bytes = base64.b64decode(str(export_result["glb_b64"]).encode("ascii"))
        elif export_result.get("glb_path"):
            p = Path(str(export_result["glb_path"]))
            if p.is_file():
                glb_bytes = p.read_bytes()
        if glb_bytes is None and not export_result.get("report"):
            return self._server.version
        return self.publish(glb_bytes, export_result.get("report"), focus=export_result.get("focus"))

    def open_browser(self):
        if not self.closed:
            webbrowser.open(self.url)

    def close(self):
        self._server.close()
