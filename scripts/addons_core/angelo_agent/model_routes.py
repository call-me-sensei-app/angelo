# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Canonical GenAI model families and explicit billing-route mappings (fal <-> BytePlus <-> Tripo/Meshy + Team).

No Blender dependency. Every billing route remains explicit: switching routes requires an explicit ``target_mode`` and
capability validation, never silently dropping inputs (reference videos, multi-view images) or inferring billing routes.
"""

from typing import NamedTuple

from .provider_registry import PROVIDER_NAMES, SPECS, is_team, model_kind, service_mode, team_mode
from .ui_text import iface_, join as join_text


def _family(kind, name, direct_mode, direct_model, fal_model, **extra):
    routes = {direct_mode: direct_model}
    if (direct_team := team_mode(direct_mode)):
        routes[direct_team] = direct_model
    routes.update(fal_api=fal_model, fal_team=fal_model)
    for extra_mode, extra_model in extra.items():
        routes[extra_mode] = extra_model
        if (extra_team := team_mode(extra_mode)):
            routes[extra_team] = extra_model
    return {"kind": kind, "name": name, "routes": routes}


CANONICAL_MODELS = {
    # Images: BytePlus ModelArk <-> fal.ai
    "bytedance/seedream-5.5": _family("IMAGE", "Seedream 5.5", "seedream_api", "dola-seedream-5-5-261028", "seedream-5.5"),
    "bytedance/seedream-5.0-pro": _family("IMAGE", "Seedream 5.0 Pro", "seedream_api", "dola-seedream-5-0-pro-260628", "seedream-5.0-pro"),
    "bytedance/seedream-5.0-flash": _family("IMAGE", "Seedream 5.0 Flash", "seedream_api", "dola-seedream-5-0-flash-260915", "seedream-5.0-flash"),
    # Video: BytePlus ModelArk <-> fal.ai
    "bytedance/seedance-2.6": _family("VIDEO", "Seedance 2.6", "seedream_api", "dreamina-seedance-2-6-261215", "seedance-2.6"),
    "bytedance/seedance-2.6-flash": _family("VIDEO", "Seedance 2.6 Flash", "seedream_api", "dreamina-seedance-2-6-flash-261215", "seedance-2.6-flash"),
    "bytedance/seedance-2.5": _family("VIDEO", "Seedance 2.5", "seedream_api", "dreamina-seedance-2-5-260628", "seedance-2.5"),
    "bytedance/seedance-2.5-flash": _family("VIDEO", "Seedance 2.5 Flash", "seedream_api", "dreamina-seedance-2-5-flash-261115", "seedance-2.5-flash"),
    "bytedance/seedance-2.0": _family("VIDEO", "Seedance 2.0", "seedream_api", "dreamina-seedance-2-0-260128", "seedance-2.0"),
    "bytedance/seedance-2.0-fast": _family("VIDEO", "Seedance 2.0 Fast", "seedream_api", "dreamina-seedance-2-0-fast-260128", "seedance-2.0-fast"),
    "bytedance/seedance-2.0-mini": _family("VIDEO", "Seedance 2.0 Mini", "seedream_api", "dreamina-seedance-2-0-mini-260615", "seedance-2.0-mini"),
    # Video: Alibaba Cloud Model Studio <-> fal.ai <-> Higgsfield
    "alibaba/happy-wan": _family("VIDEO", "HappyWan", "model_studio_api", "happywan", "happy-wan",
                                 higgsfield_api="hf-happy-wan"),
    "alibaba/happy-wan-prime": _family("VIDEO", "HappyWan Prime", "model_studio_api", "happywan-prime", "happy-wan-prime",
                                       higgsfield_api="hf-happy-wan-prime"),
    # Video: Kling AI direct <-> fal.ai <-> Higgsfield
    "kling/4.5-preview": _family("VIDEO", "Kling 4.5 Preview", "kling_api", "kling-4.5-preview", "kling-v4.5-preview",
                                 higgsfield_api="hf-kling-4.5-preview"),
    # 3D: Tripo / Meshy direct <-> fal.ai
    "tripo/p2": _family("3D", "Tripo P2", "tripo_api", "P2-20260801", "tripo-p2"),
    "tripo/3.1": _family("3D", "Tripo 3.1", "tripo_api", "v3.1-20260211", "tripo-h3.1"),
    "meshy/7.1": _family("3D", "Meshy 7.1", "meshy_api", "meshy-7.1", "meshy-7.1"),
}

_BY_MODE_MODEL = {
    (mode, model): family_id
    for family_id, family in CANONICAL_MODELS.items()
    for mode, model in family["routes"].items()
}


class RouteOption(NamedTuple):
    connection_id: str
    mode: str
    model: str
    route_label: str
    capability_notes: tuple
    estimated_price: float | None


def effective_mode(mode, team=None):
    """Resolve a personal mode + optional ``team`` flag to the concrete registry mode."""
    if not mode or mode not in SPECS:
        return mode
    if team is True and not is_team(mode):
        return team_mode(mode) or mode
    if team is False and is_team(mode):
        return service_mode(mode)
    return mode


def route_label(mode, team=None, *, translate=True):
    """Explicit billing-route badge: 'BytePlus · direct', 'BytePlus · Team', 'fal', 'fal · Team', etc."""
    concrete = effective_mode(mode, team=team)
    spec = SPECS.get(concrete)
    if not spec:
        return ""
    provider = PROVIDER_NAMES.get(spec["provider"], spec["provider"])
    if spec["provider"] == "FAL":
        if is_team(concrete):
            return iface_("{provider} · Team", provider=provider) if translate else f"{provider} · Team"
        return provider
    if is_team(concrete):
        return iface_("{provider} · Team", provider=provider) if translate else f"{provider} · Team"
    return iface_("{provider} · direct", provider=provider) if translate else f"{provider} · direct"


def canonical_id(mode, model, *, team=None):
    """Canonical multi-route family ID for an exact ``(mode, model)`` pair, or None."""
    return _BY_MODE_MODEL.get((effective_mode(mode, team=team), model))


def capability_notes(mode, model):
    """Short factual capability notes differentiating routes of a model family (matching effective worker caps)."""
    svc = service_mode(mode) if mode in SPECS else mode
    kind = model_kind(mode, model) if mode in SPECS else None
    notes = []
    if kind == "VIDEO":
        from . import fal_models
        entry = fal_models.spec(model)
        ref_caps = fal_models.capabilities(model, fal_models.REFERENCE) or {}
        max_vids = ref_caps.get("reference_videos", 0)
        if max_vids == 1:
            notes.append("Up to 1 reference video")
        elif max_vids > 1:
            notes.append(f"Up to {max_vids} reference videos")
        else:
            notes.append("No reference videos")
        if "4k" in entry["resolutions"]:
            notes.append("Up to 4K")
        if svc in {"seedream_api", "kling_api"}:
            notes.append("No cancel after start")
    elif kind == "IMAGE" and svc == "fal_api":
        from . import fal_image
        spec = fal_image.MODELS.get(model, {})
        if "transparent" in spec.get("background", ()):
            notes.append("Transparent PNG")
        notes.append("/".join(spec.get("resolutions", ())))
    elif kind == "IMAGE" and svc == "seedream_api":
        from .provider_registry import SEEDREAM_IMAGE_CONTROLS
        notes.extend(("/".join(SEEDREAM_IMAGE_CONTROLS.get(model, {}).get("resolution", ("2K", "4K"))), "Inline upload"))
    elif kind == "3D" and svc == "fal_api":
        from . import fal_3d
        if (imgs := fal_3d.MODELS.get(model, {}).get("images", 1)) > 1:
            notes.append(f"Multi-view up to {imgs} images")
        if model == "meshy-7.1":
            notes.append("Single-stage queue")
    elif kind == "3D" and svc in {"meshy_api", "tripo_api"}:
        notes.append("Single image or text")
        if svc == "meshy_api":
            notes.append("Two-stage textured text")
    return tuple(n for n in notes if n)


def _default_price_options(kind, model, options):
    if options is not None:
        return dict(options)
    if kind == "VIDEO":
        from . import fal_models
        return fal_models.defaults(model)
    return {"texture": True} if kind == "3D" else {"aspect": "1:1", "resolution": "2K"}


def routes_for(family_id, available_connections=None, *, options=None, references=0):
    """Ordered ``RouteOption`` entries for ``family_id`` (optionally filtered to ``available_connections``)."""
    family = CANONICAL_MODELS.get(family_id)
    if family is None:
        return []
    from . import flow_prices
    kind, route_map = family["kind"], family["routes"]

    def make_option(conn_id, mode, model):
        opts = _default_price_options(kind, model, options)
        return RouteOption(conn_id, mode, model, route_label(mode), capability_notes(mode, model),
                           flow_prices.estimate(mode, model, opts, references))

    if available_connections is None:
        return [make_option("", mode, model) for mode, model in route_map.items()]
    by_mode = {}
    for item in available_connections:
        if not isinstance(item, dict) or ("ready" in item and not item["ready"]):
            continue
        concrete = effective_mode(item.get("mode", ""), team=item.get("team"))
        if concrete not in route_map:
            continue
        if "connection" in item and item.get("id") and item["id"] != route_map[concrete]:
            continue
        by_mode.setdefault(concrete, []).append(item["connection"] if "connection" in item else item.get("id", ""))
    seen, results = set(), []
    for mode, model in route_map.items():
        for conn_id in by_mode.get(mode, ()):
            if (conn_id, mode, model) not in seen:
                seen.add((conn_id, mode, model))
                results.append(make_option(conn_id, mode, model))
    return results


def _registered(mode, model):
    return any(m["id"] == model for m in SPECS[mode].get("models", ()))


def _family_target(family_id, target_mode):
    target = CANONICAL_MODELS[family_id]["routes"].get(target_mode)
    if not target:
        raise ValueError(f"Model family '{family_id}' is not available on {route_label(target_mode, translate=False)}")
    return target


def _lookup_target(target_mode, model_or_canonical, source_mode):
    if model_or_canonical in CANONICAL_MODELS:
        return _family_target(model_or_canonical, target_mode)
    if source_mode is not None:
        if source_mode not in SPECS:
            raise ValueError(f"Unknown source generation mode '{source_mode}'")
        if (cid := canonical_id(source_mode, model_or_canonical)):
            return _family_target(cid, target_mode)
        if service_mode(source_mode) == service_mode(target_mode) and _registered(target_mode, model_or_canonical):
            return model_or_canonical
        raise ValueError(
            f"Model '{model_or_canonical}' on {route_label(source_mode, translate=False)} "
            f"has no mapping to {route_label(target_mode, translate=False)}"
        )
    families = [fid for fid, fam in CANONICAL_MODELS.items() if model_or_canonical in fam["routes"].values()]
    if len(families) == 1:
        return _family_target(families[0], target_mode)
    if _registered(target_mode, model_or_canonical):
        return model_or_canonical
    raise ValueError(f"Model '{model_or_canonical}' has no mapping to {route_label(target_mode, translate=False)}")


def _validate_target(target_mode, target_model, options, references, frames, reference_videos):
    svc, kind = service_mode(target_mode), model_kind(target_mode, target_model)
    label, opts = route_label(target_mode, translate=False), dict(options or {})
    if kind == "VIDEO":
        from . import fal_models
        entry = fal_models.spec(target_model)
        vmode = fal_models.mode_for(frames > 0, frames > 1, references, reference_videos)
        caps = fal_models.capabilities(target_model, vmode)
        if caps is None:
            raise ValueError(f"{entry['name']} on {label} does not support this input mode ({vmode})")
        max_vids = caps["reference_videos"]
        max_refs = caps["references"]
        if reference_videos > max_vids:
            raise ValueError(f"{entry['name']} on {label} does not support {reference_videos} reference video(s) (max {max_vids})")
        if references > max_refs:
            raise ValueError(f"{entry['name']} on {label} accepts at most {max_refs} reference image(s)")
        if frames > 2 or (frames == 2 and not caps["last_frame"]):
            raise ValueError(f"{entry['name']} on {label} does not support {frames} keyframe(s)")
        if "resolution" in opts and opts["resolution"] not in caps["resolutions"]:
            raise ValueError(f"{entry['name']} on {label} does not support resolution '{opts['resolution']}'")
        aspects = caps["aspects"]
        if "aspect" in opts and aspects and opts["aspect"] not in aspects:
            raise ValueError(f"{entry['name']} on {label} does not support aspect ratio '{opts['aspect']}'")
        if opts.get("audio") and not caps["audio"]:
            raise ValueError(f"{entry['name']} on {label} does not support generated audio")
        fal_models.checked_options(target_model, vmode, opts)
        return
    if reference_videos or frames:
        raise ValueError(f"Video inputs are not supported by {kind} model '{target_model}' on {label}")
    from .studio_controls import capabilities
    ctrl = capabilities(svc, target_model)
    if not ctrl.get("references_min", 0) <= references <= ctrl.get("references_max", 4):
        raise ValueError(f"'{target_model}' on {label} does not accept {references} reference image(s)")
    if kind == "IMAGE":
        for key in ("resolution", "aspect"):
            if key in opts and opts[key] not in ctrl[key]:
                raise ValueError(f"'{target_model}' on {label} does not support {key} '{opts[key]}'")
        for key in ("background", "quality"):
            val = opts.get(key)
            if val not in (None, "", "auto") and (key not in ctrl or val not in ctrl[key]):
                raise ValueError(f"'{target_model}' on {label} does not support {key} '{val}'")
        if opts.get("size"):
            if svc == "fal_api":
                from . import fal_image
                fal_image.dimensions(target_model, opts.get("aspect", "1:1"), opts.get("resolution", "2K"), opts["size"])
            else:
                from .studio_state import image_dimensions
                image_dimensions(opts.get("aspect", "1:1"), opts.get("resolution", "2K"), opts["size"], svc, target_model)
    elif kind == "3D":
        if "polycount" in opts:
            lo, hi = ctrl["polycount"]["minimum"], ctrl["polycount"]["maximum"]
            if not lo <= int(opts["polycount"]) <= hi:
                raise ValueError(f"'{target_model}' on {label} polycount must be between {lo:,} and {hi:,}")
        if "texture" in opts and bool(opts["texture"]) not in ctrl["texture"]:
            raise ValueError(f"'{target_model}' on {label} does not support texture={opts['texture']}")


def resolve_portable_model(target_mode, model_or_canonical, *, source_mode=None, options=None,
                           references=0, frames=0, reference_videos=0):
    """Remap a model or canonical ID to ``target_mode`` while strictly validating capabilities (never drops inputs)."""
    if target_mode not in SPECS:
        raise ValueError(f"Unknown target generation mode '{target_mode}'")
    target_model = _lookup_target(target_mode, model_or_canonical, source_mode)
    _validate_target(target_mode, target_model, options, references, frames, reference_videos)
    return target_model


def catalog_metadata(entry):
    """Route badge and optional canonical family ID for a Studio/Flow catalog entry."""
    mode, model, team = entry.get("mode", ""), entry.get("id", ""), entry.get("team")
    data = {"route_label": route_label(mode, team=team, translate=False)}
    if (cid := canonical_id(mode, model, team=team)):
        data["canonical_id"] = cid
    return data


def picker_description(model, state):
    """Media Studio model-picker description: explicit route badge, price estimate, and account name."""
    from . import flow_prices, media_disclosure, studio_video_ui
    from .studio_state import setup_text
    badge, account, kind = route_label(model["mode"], team=model.get("team")), setup_text(model, "account"), state.get("kind")
    if kind == "VIDEO":
        note = studio_video_ui.rate_note(model["mode"], model["id"], state.get("video_resolution", ""))
    elif kind in {"IMAGE", "3D"}:
        chosen = ({k: state[k] for k in ("aspect", "resolution", "quality", "background", "size") if k in state}
                  if kind == "IMAGE" else {"polycount": state.get("polycount", "10000"), "texture": state.get("texture", True)})
        est = flow_prices.estimate(model["mode"], model["id"], chosen, len(state.get("references", ())))
        note = "" if est is None else f"≈ ${media_disclosure.amount(est)}"
    else:
        note = ""
    return join_text([part for part in (badge, note, account) if part])
