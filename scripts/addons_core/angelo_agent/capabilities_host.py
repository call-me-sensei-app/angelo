# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``angelo_agent_capabilities``: the discovery answers (tool families, action kinds, queries, checks, recipes) with
this build's runtime facts. Split out of ``blender_tools``; ``BlenderExecutor`` answers the tool here."""

import copy
from pathlib import Path

import bpy


def _deformable_backend_facts():
    """Report deformable solver backend and learned-weights readiness via lazy safe import."""
    recommended, device, weights_ready = 'NUMPY', 'NumPy CPU', False
    try:
        from . import deformable_native_bridge
        info = deformable_native_bridge.native_backend_info()
        if isinstance(info, dict):
            recommended = str(info.get('recommended_backend') or recommended)
            device = str(info.get('device_name') or device)
    except Exception:  # noqa: BLE001 - optional native bridge never fails capabilities discovery.
        pass
    try:
        from .deformable_solver_utils import default_neural_weights_path
        weights_ready = bool(default_neural_weights_path().is_file())
    except Exception:  # noqa: BLE001 - fallback stat without requiring numpy in lightweight host stubs.
        weights_ready = (Path(__file__).resolve().parent / 'assets' / 'deformable_opt_2026_12_08.npz').is_file()
    return {
        'recommended_backend': recommended,
        'device_name': device,
        'neural_weights_ready': weights_ready,
    }


def _runtime_facts():
    """This build's feature availability without importing action_kernels or copying the full action catalog."""
    opts = bpy.app.build_options
    opensubdiv = bool(opts.opensubdiv)
    features = {'opensubdiv': opensubdiv}
    if hasattr(opts, 'openvdb'):
        features['openvdb'] = bool(opts.openvdb)
        features['deformable_backend'] = _deformable_backend_facts()
    try:
        from . import system_readiness
        features['system_readiness'] = system_readiness.compact_capabilities_summary()
    except Exception:  # noqa: BLE001 - optional readiness probe never breaks discovery.
        pass
    return {
        'runtime_features': features,
        'unavailable_in_this_build': [] if opensubdiv else [
            'modifier SUBSURF with nonzero levels',
            'geometry node SUBDIVIDE_MESH with nonzero Level'],
    }


def _available_operators():
    """The guide's required operators this build registers (C++ and Python operators alike)."""
    from . import api_lookup, feature_guide
    wanted = {name for guide in feature_guide.GUIDES for name in guide.requires}
    available = set()
    for idname in wanted:
        module, sep, operator = idname.partition(".")
        if not sep:
            continue
        found = False
        try:
            found = api_lookup._operator(bpy, idname) is not None
        except AttributeError:
            found = False
        if not found:
            found = getattr(bpy.types, module.upper() + "_OT_" + operator, None) is not None
        if found:
            available.add(idname)
    return available


def _feature_facts():
    """The FEATURES family's facts of this build and computer: the operators registered and the engines detected
    (names only, ``engine_suggest_ui``)."""
    from . import engine_suggest_ui
    return _available_operators(), engine_suggest_ui.facts()


def agent_capabilities(family, names=None, controller=None):
    from .action_catalog import action_capabilities, ACTION_SCHEMAS, CAPABILITIES
    from .plan_schema import lookup, deferred_index
    from .scene_spec import SCENE_TOOLS
    from .validation_spec import validation_capabilities
    from .action_recipes import recipe_capabilities
    from .routing import TOOLSET_VERSION
    result = {'toolset_version':TOOLSET_VERSION,'blender_version':bpy.app.version_string,
              'scene_changed':False,'permissions':'Discovery does not grant permission; the configured host approval policy still applies.'}
    from .team_library_access import hidden_tools
    from . import parallel_access
    team_hidden = hidden_tools()
    worker_hidden = parallel_access.discovery_hidden(controller)
    hidden = team_hidden | worker_hidden   # A worker chat's: only what it may call.
    if names:
        names = [n[6:] if isinstance(n, str) and n.startswith("more__") else n for n in names]
    if family=='FEATURES':   # Angelo's app features (feature_guide), with this build's and computer's facts.
        from . import feature_guide
        available, engines = _feature_facts()
        if names:
            return dict(result,**lookup(family,names,hidden,available,engines,see=lambda: available))
        return dict(result,**feature_guide.index(available,engines))
    if names:
        found = dict(result,**lookup(family,names,hidden,see=lambda: _feature_facts()[0]),   # Unknown names: where.
                     **({'runtime':_runtime_facts()} if family=='ACTIONS' else {}))
        if family=='TOOLS' and worker_hidden:
            from .tool_specs import TOOL_MAP
            blocked = [n for n in names if n in TOOL_MAP and n in worker_hidden and n not in team_hidden]
            if blocked:
                found['unavailable_in_worker'] = {
                    'tools': blocked,
                    'note': (
                        'These tools exist in Angelo but do not run inside a background worker Blender directly '
                        '(use Angelo\'s main window or a hidden session; host-managed background file sessions '
                        'may intercept specific tools such as angelo_job_start(kind=\'RENDER_STILL\')).'
                    ),
                }
        if family=='ACTIONS':   # A feature doing these actions' work as a whole, one line each (Guide.instead_of).
            from . import feature_guide
            related = feature_guide.see_also(names, _available_operators())
            if related:
                found['see_also'] = related
        return found
    if family=='TOOLS':
        return dict(result,**deferred_index(hidden))
    if family=='ACTIONS':
        from .action_catalog import action_index
        return dict(result,**action_index(),runtime=_runtime_facts())
    if family=='QUERIES':
        return dict(result,queries=copy.deepcopy(SCENE_TOOLS))
    if family=='CHECKS':
        return dict(result,**validation_capabilities())
    if family=='RECIPES':
        return dict(result,**recipe_capabilities())
    limits = {k: v for k, v in copy.deepcopy(CAPABILITIES).items() if k != 'kinds'}
    return dict(result,families=['ACTIONS','QUERIES','CHECKS','RECIPES','TOOLS','FEATURES'],action_kinds=list(ACTION_SCHEMAS),
                limits=limits,runtime=_runtime_facts(),
                workflow=['Observe exact document handles/revisions','Apply a tested recipe in one call, or expand it to review or extend',
                          'Submit a bounded program with expected checks','Inspect staged preview or verified commit'],
                cancellation='Cooperative between staged operations; a running native kernel or privileged script remains atomic.',
                fallback='Unsupported actions require separately reviewed Blender Python. Never infer an action from arbitrary RNA metadata.',
                project_memory='angelo_memory_read/update preserve bounded project facts, not permissions or hidden reasoning.',
                api_lookup='angelo_blender_api exposes installed RNA/BMesh documentation without execution.',
                visual_observation='angelo_view returns read-only SOLID, WIREFRAME, MATCAP, CURVATURE, MATERIAL, LIT (scene lights and world), ATTRIBUTE (colour attributes), UV_CHECKER, WEIGHT (vertex weights), DEPTH, SILHOUETTE (pure B&W geometric mask) or RENDERED images; sheet=true packs 2-12 angles (incl. 45-deg turnaround) into one contact sheet, isolate=true hides non-targets, against=<view_id> computes before/after diff heatmaps or silhouette IoU, crop="HOTSPOT" magnifies top defects, and views[].reference + compare (PAIR|OVERLAY|OUTLINE|HEATMAP, incl. axis+reference) compares against attached images; with image it shows a finished render or pass, IMAGE:<name>, UV, or EDITOR; reuse a view_id for identical before/after cameras.',
                metrics='angelo_agent_metrics reports recorded local timing; it is not an end-to-end speed guarantee.')
