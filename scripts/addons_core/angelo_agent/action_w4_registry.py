# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Aggregated Wave 4 deferred native-action specs, rules, and work bounds (no bpy).

Centralizes Wave 4 extension tables so ``action_schemas``, ``action_catalog``, and
``kind_notes`` remain strictly under the 500-line module budget.
"""

from . import (
    action_mesh_hygiene_spec as _hygiene,
    action_parametric_spec as _param,
    action_pbr_spec as _pbr,
    action_placement_spec as _place,
    action_studio_spec as _studio,
)

W4_SCHEMAS = {
    **_param.PARAMETRIC_SCHEMAS,
    **_hygiene.HYGIENE_SCHEMAS,
    'material_pbr_preset': _pbr.MATERIAL_PBR_PRESET_SCHEMA,
    'scene_studio_setup': _studio.SCENE_STUDIO_SETUP_SCHEMA,
    **_place.PLACEMENT_SCHEMAS,
}

W4_INDEXED_KINDS = _hygiene.HYGIENE_INDEXED_KINDS | frozenset({'material_pbr_preset'})
W4_TOPOLOGY_KINDS = _hygiene.HYGIENE_TOPOLOGY_KINDS
W4_CREATE_KINDS = _param.PARAMETRIC_CREATE_KINDS | _place.PLACEMENT_CREATE_KINDS

W4_MUTATIONS = {
    **_param.PARAMETRIC_MUTATIONS,
    **_hygiene.HYGIENE_MUTATIONS,
    **_pbr.PBR_MUTATIONS,
    **_studio.STUDIO_MUTATIONS,
    **_place.PLACEMENT_MUTATIONS,
}

W4_CREATES = {
    **_param.PARAMETRIC_CREATES,
    **_pbr.PBR_CREATES,
    **_studio.STUDIO_CREATES,
    **_place.PLACEMENT_CREATES,
}

W4_NOTES = {
    **_param.PARAMETRIC_NOTES,
    **_hygiene.HYGIENE_NOTES,
    'material_pbr_preset': _pbr.PBR_NOTE,
    'scene_studio_setup': _studio.STUDIO_NOTE,
    **_place.PLACEMENT_NOTES,
}


def w4_spec_rules():
    return {
        **_param.parametric_spec_rules(),
        **_hygiene.hygiene_spec_rules(),
        'material_pbr_preset': _pbr.canonical_material_pbr_preset,
        'scene_studio_setup': _studio.canonical_scene_studio_setup,
        'object_place_on_surface': _place.canonical_object_place_on_surface,
        'object_arrange': _place.canonical_object_arrange,
    }


def w4_resource_overrides(kind, params, mutates, creates, properties):
    if kind == 'scene_studio_setup':
        mutates, creates, properties = _studio.studio_resource_overrides(params)
        return mutates, creates, properties
    if kind == 'object_arrange':
        mutates, creates = _place.arrange_resource_overrides(params)
        return mutates, creates, properties
    ov_mut, ov_prop = _hygiene.hygiene_resource_overrides(kind, params)
    if ov_mut is not None:
        return ov_mut, creates, ov_prop
    return mutates, creates, properties


def w4_estimated_counts(kind, params, vertices, edges, faces):
    if kind in _param.PARAMETRIC_SCHEMAS:
        return _param.parametric_counts(kind, params)
    if kind in _hygiene.HYGIENE_SCHEMAS:
        return _hygiene.hygiene_counts(kind, params, vertices, edges, faces)
    if kind == 'object_arrange' and params['mode'] == 'MIRROR_GEOMETRY' and params['merge_into_target']:
        return vertices * 2, edges * 2, faces * 2
    return None


def w4_affected_references(kind, params):
    if kind == 'scene_studio_setup':
        return _studio.studio_references(params)
    if kind in {'object_place_on_surface', 'object_arrange'}:
        return _place.placement_references(kind, params)
    return ()


def w4_written_references(kind, params):
    if kind == 'object_arrange':
        return _place.arrange_written_sources(params)
    return ()
