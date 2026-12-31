# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender runtime support for ``angelo_view`` target isolation, B&W SILHOUETTE shading,
and lossless ``against`` baseline resolution.

All mutations for ``isolate=True`` are strictly temporary view-layer base hides restored and
verified in ``finally`` together with exact selection and active object; lights, probes, and
cameras stay visible (indirect shadows/occlusion/emission from hidden meshes are omitted).
Diagnostic finalization lives in ``view_diag_finalize`` (re-exported here).
"""

import concurrent.futures
import contextlib
import json
import time

from . import view_cache, view_diag_math
from .refusal_codes import RefusalError, coded
from .view_diag_finalize import _tile_label, _write_one, finalize_diagnostic_views  # noqa: F401
from .view_png import encode_png

SILHOUETTE_NOTE = (
    "Pure black-and-white geometric silhouette mask drawn by the host: white where target surfaces/curves cover, "
    "black elsewhere (material transparency/alpha-clip is not evaluated; isolated to targets when given). "
    "Not a render, and not authority for edits."
)
ISOLATE_KEYS = (("Object", "hide_viewport"), ("LayerObjects", "active"))
_KEEP_TYPES = frozenset({"LIGHT", "LIGHT_PROBE", "CAMERA", "SPEAKER"})
_DRAW_TYPES = frozenset({"MESH", "CURVE", "SURFACE", "FONT", "META", "CURVES",
                         "GREASEPENCIL", "POINTCLOUD", "VOLUME"})
_DERIVED_LAYOUTS = frozenset({
    "STRIP", "PAIR", "HEATMAP", "HOTSPOT_CROP", "ANNOTATED", "CROPPED", "CONTACT_SHEET",
    "DIFF_CONTACT_SHEET", "REFERENCE_LEFT_VIEW_RIGHT", "REFERENCE_OVER_VIEW",
    "OUTLINES_ON_VIEW", "DIFF_HEATMAP_ON_VIEW",
})
_SENTINEL = object()


def _call_layer(fn, *args, layer):
    try:
        return fn(*args, view_layer=layer)
    except TypeError:
        return fn(*args)


def _is_instancer(obj):
    return getattr(obj, "type", "") == "EMPTY" and getattr(obj, "instance_type", "NONE") != "NONE"


@contextlib.contextmanager
def isolate_targets(window, objects):
    """Temporarily hide non-target drawable/instancing objects in ``window.view_layer`` and verify restoration."""
    layer = window.view_layer
    target_uids = {obj.session_uid for obj in objects}
    layer_objs_col = getattr(layer, "objects", None)
    layer_objs = list(layer_objs_col or ())
    has_active_attr = layer_objs_col is not None and hasattr(layer_objs_col, "active")
    saved_active = getattr(layer_objs_col, "active", None) if has_active_attr else _SENTINEL

    to_hide, saved_selection = [], []
    for obj in layer_objs:
        if hasattr(obj, "select_get") and _call_layer(obj.select_get, layer=layer):
            saved_selection.append(obj)
        if obj.session_uid in target_uids or getattr(obj, "type", "") in _KEEP_TYPES:
            continue
        otype = getattr(obj, "type", "")
        if otype not in _DRAW_TYPES and not _is_instancer(obj):
            continue
        if hasattr(obj, "visible_get") and not _call_layer(obj.visible_get, layer=layer):
            continue
        if hasattr(obj, "hide_set"):
            to_hide.append(obj)

    blocking = [obj for obj in to_hide if getattr(obj, "mode", "OBJECT") != "OBJECT"]
    if not blocking and saved_active not in (_SENTINEL, None):
        if (getattr(saved_active, "session_uid", None) not in target_uids
                and getattr(saved_active, "type", "") in _DRAW_TYPES
                and getattr(saved_active, "mode", "OBJECT") != "OBJECT"):
            blocking.append(saved_active)
    if blocking:
        names = ", ".join(getattr(o, "name", "?") for o in blocking[:3])
        raise coded(
            RuntimeError(f"Cannot isolate targets while non-target object ({names}) is in Edit or Sculpt mode; "
                         "switch to Object Mode or include it in targets"),
            "VALIDATION",
        )

    hidden = []
    try:
        for obj in to_hide:
            _call_layer(obj.hide_set, True, layer=layer)
            hidden.append(obj)
        if hidden:
            layer.update()
        yield len(hidden)
    finally:
        errors = []
        for obj in reversed(hidden):
            try:
                _call_layer(obj.hide_set, False, layer=layer)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"unhide {getattr(obj, 'name', '?')}: {exc}")
        saved_uids = {obj.session_uid for obj in saved_selection}
        for obj in layer_objs:
            if hasattr(obj, "select_get") and hasattr(obj, "select_set"):
                cur_sel = bool(_call_layer(obj.select_get, layer=layer))
                want_sel = obj.session_uid in saved_uids
                if cur_sel != want_sel:
                    try:
                        _call_layer(obj.select_set, want_sel, layer=layer)
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"select {getattr(obj, 'name', '?')}: {exc}")
        if has_active_attr and saved_active is not _SENTINEL:
            if getattr(layer_objs_col, "active", _SENTINEL) != saved_active:
                try:
                    layer_objs_col.active = saved_active
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"active: {exc}")
        if hidden:
            try:
                layer.update()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"view_layer.update: {exc}")
        for obj in hidden:
            if hasattr(obj, "hide_get") and _call_layer(obj.hide_get, layer=layer):
                errors.append(f"verify hidden {getattr(obj, 'name', '?')}")
        for obj in layer_objs:
            if hasattr(obj, "select_get"):
                if bool(_call_layer(obj.select_get, layer=layer)) != (obj.session_uid in saved_uids):
                    errors.append(f"verify selection {getattr(obj, 'name', '?')}")
        if has_active_attr and saved_active is not _SENTINEL:
            if getattr(layer_objs_col, "active", _SENTINEL) != saved_active:
                errors.append("verify active object mismatch")
        if errors:
            raise RuntimeError("Could not restore isolated view state: " + "; ".join(errors))


def _visible_drawables(window):
    layer = window.view_layer
    return [obj for obj in window.scene.objects
            if (obj.type in _DRAW_TYPES or _is_instancer(obj))
            and (not hasattr(obj, "visible_get") or _call_layer(obj.visible_get, layer=layer))]


def _encode_silhouette(plan, mask):
    rgba, facts = view_diag_math.silhouette_picture(mask)
    plan["silhouette"].update(facts)
    return plan.get("encode", encode_png)(rgba, plan["width"], plan["height"])


def capture_silhouette(window, plans, objects, checked):
    """``view_capture`` capture handler for ``SILHOUETTE`` shading (pure B&W geometric mask, 0 scene writes)."""
    from . import view_silhouette
    started = time.perf_counter()
    drawn_objs = list(objects) if objects else _visible_drawables(window)
    shapes, totals = view_silhouette.geometry(window, drawn_objs)
    offscreens = {}
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(plans) or 1, thread_name_prefix="AngeloViewPNG") as pool:
            futures = {}
            for index, plan in enumerate(plans):
                mask, _depth, plan["silhouette"] = view_silhouette.draw(
                    shapes, plan["camera"], plan["width"], plan["height"], need_mask=True, offscreens=offscreens)
                plan["silhouette"].pop("strands", None)
                futures[index] = pool.submit(_encode_silhouette, plan, mask)
            drawn = time.perf_counter()
            encoded = {index: future.result() for index, future in futures.items()}
    finally:
        for offscreen in offscreens.values():
            offscreen.free()
    uncertainty = []
    if totals.get("not_drawn"):
        uncertainty.append({"code": "silhouette_targets_not_drawn",
                            "detail": "%d targets have no surface or curves to draw" % totals["not_drawn"]})
    if totals.get("particle_hair_cut_at_points"):
        uncertainty.append({"code": "silhouette_particle_hair_cut",
                            "detail": "Particle hair was truncated at %d points in the silhouette mask"
                                      % totals["particle_hair_cut_at_points"]})
    return {"encoded": encoded, "unavailable": [], "compiling": False,
            "draw_wall_ms": (drawn - started) * 1000, "encode_wait_wall_ms": (time.perf_counter() - drawn) * 1000,
            "uncertainty": uncertainty}


def _item_key(item):
    return json.dumps(item, sort_keys=True, separators=(",", ":")) if type(item) is dict else str(item)


def _cam_fingerprint(camera):
    if not isinstance(camera, dict) or "view_matrix" not in camera or "projection_matrix" not in camera:
        return None
    return (
        tuple(round(float(v), 5) for row in camera["view_matrix"] for v in row),
        tuple(round(float(v), 5) for row in camera["projection_matrix"] for v in row),
    )


def resolve_locked_sheet_cameras(checked, epoch, scene_uid):
    """Lock per-tile cameras by canonical item identity when ``against`` names a prior contact sheet."""
    if not checked.get("against"):
        return None
    ag_vid, _ = view_diag_math.parse_against(checked["against"])
    try:
        base = view_cache.baselines.resolve(ag_vid, epoch=epoch, scene_uid=scene_uid)
    except ValueError:
        return None
    tiles_by_key = None
    if isinstance(base, dict) and base.get("is_sheet"):
        tiles_by_key = {t["item_key"]: (t["camera"], (int(t["width"]), int(t["height"]))) for t in base["tiles"]}
    else:
        try:
            prev = view_cache.cameras.resolve(ag_vid, epoch=epoch, scene_uid=scene_uid)
        except ValueError:
            prev = None
        if isinstance(prev, dict) and isinstance(prev.get("sheet_items"), list) and isinstance(prev.get("sheet_cameras"), list):
            rects = prev.get("content_rects") or prev.get("sheet_rects") or []
            if len(prev["sheet_items"]) == len(prev["sheet_cameras"]):
                tiles_by_key = {}
                for idx, (it, cam) in enumerate(zip(prev["sheet_items"], prev["sheet_cameras"])):
                    sz = (int(rects[idx][2] - rects[idx][0]), int(rects[idx][3] - rects[idx][1])) if idx < len(rects) else None
                    tiles_by_key[_item_key(it)] = (cam, sz)
    if not tiles_by_key:
        return None
    matched = []
    for item in checked["views"]:
        hit = tiles_by_key.get(_item_key(item))
        if hit is None:
            return None
        cam, sz = hit
        cdict = dict(cam, reused_from=ag_vid)
        if sz is not None and sz[0] > 0 and sz[1] > 0:
            cdict["locked_tile_size"] = sz
        matched.append(cdict)
    return matched


def _load_against_baseline(references, against_spec, epoch, scene_uid, *, want_sheet=False, requested_items=()):
    """Load lossless raw baseline from ``view_cache.baselines`` (or raw disk PNG) with strict layout checks."""
    from .post_review_guide import _decode_png_bytes_rgba
    vid, mode = view_diag_math.parse_against(against_spec)
    try:
        cached = view_cache.baselines.resolve(vid, epoch=epoch, scene_uid=scene_uid)
    except ValueError as err:
        raise RefusalError(f"against: {err}", code="VALIDATION") from None

    if cached is not None:
        if want_sheet and not cached["is_sheet"]:
            raise RefusalError(
                "against: cannot compare a sheet=true capture against a single-view baseline; "
                "capture a baseline sheet with sheet=true first, or pass a single view",
                code="VALIDATION",
            )
        if cached["is_sheet"]:
            by_key = {t["item_key"]: t for t in cached["tiles"]}
            avail = [t["label"] for t in cached["tiles"]]
            tiles_rgba = {}
            for item in requested_items:
                k = _item_key(item)
                if k not in by_key:
                    raise RefusalError(
                        f"against: baseline sheet does not contain view {item!r} (available: {avail}); "
                        "pass matching views or capture a fresh baseline sheet",
                        code="VALIDATION",
                    )
                t = by_key[k]
                tiles_rgba[k] = {"rgba": _decode_png_bytes_rgba(t["png"]), "camera": t["camera"], "label": t["label"]}
            return {"view_id": vid, "mode": mode, "is_sheet": True, "shading": cached["shading"],
                    "tiles_by_key": tiles_rgba, "rgba": None, "camera": None}
        return {"view_id": vid, "mode": mode, "is_sheet": False, "shading": cached["shading"],
                "rgba": _decode_png_bytes_rgba(cached["png"]), "camera": cached.get("camera"), "tiles_by_key": None}

    cam_meta = None
    try:
        cam_meta = view_cache.cameras.resolve(vid, epoch=epoch, scene_uid=scene_uid)
    except ValueError as err:
        if "another document or scene" in str(err):
            raise RefusalError(f"against: {err}", code="VALIDATION") from None
        cam_meta = None
    if isinstance(cam_meta, dict) and cam_meta.get("derived_layout") in _DERIVED_LAYOUTS:
        raise RefusalError(
            "against: this view_id is a derived comparison/crop picture whose raw baseline was evicted; "
            "capture a fresh baseline view to compare against",
            code="VALIDATION",
        )
    try:
        path = references.attached_image(vid)
    except ValueError as err:
        raise RefusalError(f"against: {err} (pass an earlier angelo_view view_id from this chat)", code="VALIDATION") from None
    try:
        raw_bytes = path.read_bytes()
        rgba = _decode_png_bytes_rgba(raw_bytes, name=path.name)
    except Exception as err:  # noqa: BLE001
        raise RefusalError(f"against: could not decode baseline PNG ({err})", code="VALIDATION") from None

    # Inspect bounded angelo_view_meta (survives >4 MiB provenance) + review_provenance; fail closed on invalid/conflicting metadata.
    compact_meta, prov_extra = None, None
    try:
        from . import view_png
        raw_meta = view_png.read_png_text_chunk(raw_bytes, "angelo_view_meta")
        if raw_meta is not None:
            parsed = json.loads(raw_meta)
            if not isinstance(parsed, dict):
                raise RefusalError("against: baseline PNG carries malformed angelo_view_meta; capture a fresh baseline view", code="VALIDATION")
            compact_meta = parsed
    except RefusalError:
        raise
    except Exception:  # noqa: BLE001
        raise RefusalError("against: could not parse baseline PNG angelo_view_meta; capture a fresh baseline view", code="VALIDATION") from None
    try:
        from . import review_provenance, view_png
        raw_prov = view_png.read_png_text_chunk(raw_bytes, review_provenance.PROVENANCE_PNG_KEY)
        if raw_prov is not None:
            prov = json.loads(raw_prov)
            if not isinstance(prov, dict):
                raise RefusalError("against: baseline PNG carries malformed provenance; capture a fresh baseline view", code="VALIDATION")
            if isinstance(prov.get("extra"), dict):
                prov_extra = prov["extra"]
    except RefusalError:
        raise
    except ValueError as err:
        if "exceeds safety limit" not in str(err):
            raise RefusalError(f"against: corrupted baseline PNG provenance ({err}); capture a fresh baseline view", code="VALIDATION") from None
        prov_extra = None
    except Exception:  # noqa: BLE001
        raise RefusalError("against: could not parse baseline PNG provenance; capture a fresh baseline view", code="VALIDATION") from None
    sources_meta = [m for m in (compact_meta, prov_extra) if isinstance(m, dict) and m]
    if not sources_meta:
        raise RefusalError(
            "against: baseline PNG lacks verifiable layout/ownership metadata; "
            "capture a fresh baseline view to compare against",
            code="VALIDATION",
        )
    # Any presence of derived_layout (known, unknown, null, or non-string) in EITHER chunk disqualifies disk fallback.
    for meta in sources_meta:
        if "derived_layout" in meta:
            raise RefusalError(
                "against: this view_id declares a derived/non-raw layout whose lossless raw baseline was evicted; "
                "capture a fresh baseline view to compare against",
                code="VALIDATION",
            )
    if compact_meta is not None and prov_extra is not None:
        for key in ("document_epoch", "scene_uid"):
            if key in compact_meta and key in prov_extra and compact_meta[key] != prov_extra[key]:
                raise RefusalError(f"against: baseline PNG has conflicting {key} metadata; capture a fresh baseline view", code="VALIDATION")
    p_extra = dict(prov_extra or {})
    if compact_meta is not None:
        p_extra.update(compact_meta)
    if epoch is not None and p_extra.get("document_epoch") != epoch:
        raise RefusalError("against: this view_id belongs to another document epoch; capture a fresh baseline view", code="VALIDATION")
    if scene_uid is not None and p_extra.get("scene_uid") != scene_uid:
        raise RefusalError("against: this view_id belongs to another scene; capture a fresh baseline view", code="VALIDATION")

    is_sheet_cam = isinstance(cam_meta, dict) and isinstance(cam_meta.get("sheet_rects"), list)
    if want_sheet or is_sheet_cam:
        raise RefusalError(
            "against: this contact sheet's lossless raw baseline tiles are no longer cached; "
            "capture a fresh baseline sheet with sheet=true",
            code="VALIDATION",
        )
    return {"view_id": vid, "mode": mode, "is_sheet": False, "shading": (cam_meta or {}).get("shading"),
            "rgba": rgba, "camera": cam_meta, "tiles_by_key": None}
