# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The address-identity gate's ratchet: the address sites 2.3.0 R12 brought in, to convert in 2.4.0.

R12's 2.3.0 modules never went through this branch's session-number conversion; the merge kept their behaviour, so
they still hold some windows, areas and regions by address and keep the old reuse risk (a structure made after one
was freed can take its address; doc/angelo/ui_kit.rst, "Windows and areas"). They pass a window address to the
shared lookups only as ``angelo_live_windows.Address``. Each entry is (file, function, finding kind) with the
normalised statement of each finding there (the gate's ``statement``: line moves keep it, an edit changes it;
known limit: the scanner fingerprints the finding's physical source line, so a change on a continuation line of
a multiline statement leaves its first-line fingerprint unchanged). A
finding no proof or listed statement covers fails the gate, so a new site that replaces an old one in the same function
fails even when the count is unchanged; a listed statement no finding has fails as stale (remove it). The list only
shrinks.
"""

REASON = "R12 2.3.0 UI code, conversion in 2.4.0"

# (file, function, kind): (statement, ...). Generated from the merged tree (run_address_identity_gate.py --emit-baseline), then reviewed.
BASELINE = {
    ('scripts/addons_core/angelo_agent/connection_form.py', 'api_key_bind_target', 'stored'): ('_form_bindings[token] = credential_binding.provider_route(mode)',),
    ('scripts/addons_core/angelo_agent/connection_form.py', 'api_key_changed', 'stored'): ('_form_bindings[token] = credential_binding.provider_route(mode) if mode in {"codex_api", "claude_api"} else None',),
    ('scripts/addons_core/angelo_agent/connection_form.py', 'new_connection_api_key_changed', 'stored'): ('_form_bindings[token] = form_route_of(self)',),
    ('scripts/addons_core/angelo_agent/connection_form.py', 'new_connection_key_source_changed', 'stored'): ('_form_key_sources[token] = current',),
    ('scripts/addons_core/angelo_agent/fab_ui.py', 'add_to_scene', 'stored'): ('_AUTO[:] = [dict(item=value[2], window=window.as_pointer(), area=area.as_pointer(), region=region.as_pointer(),',),
    ('scripts/addons_core/angelo_agent/flow_menu_guard.py', 'closed', 'across'): ('_cover(win_ptr, None)', 'guard.focus(win_ptr, SURFACE, "", "", False)'),
    ('scripts/addons_core/angelo_agent/flow_menu_guard.py', 'closed', 'passed'): ('_cover(win_ptr, None)', 'guard.consent_regions(win_ptr, SURFACE, (), reg_ptr)'),
    ('scripts/addons_core/angelo_agent/flow_menu_guard.py', 'consent_regions', 'stored'): ('_regions[bpy.context.window.session_uid] = region.as_pointer()',),
    ('scripts/addons_core/angelo_agent/grant_focus.py', 'promise', 'stored'): ('_promise_regions[key] = _region_pointer(region)', '_promised[key] = (idname, digest)'),
    ('scripts/addons_core/angelo_agent/grant_focus.py', 'report', 'stored'): ('_shown[(window, surface)] = (idname, digest, box, bool(moves))',),
    ('scripts/addons_core/angelo_agent/grant_hints.py', 'answer', 'across'): ('show(spot)',),
    ('scripts/addons_core/angelo_agent/grant_hints.py', 'answer', 'stored'): ('_answering.spot, _answering.refused = spot, False',),
    ('scripts/addons_core/angelo_agent/grant_hints.py', 'key_answer', 'passed'): ('return answer_at(spot, function, *args, _promise=(window, surface, idname, value), **kwargs)',),
    ('scripts/addons_core/angelo_agent/grant_hints.py', 'show', 'stored'): ('_last_region[0] = pointer', '_owners[pointer] = (window_pointer, None)', '_shown[pointer] = ((x - region.x, y - region.y, width, height), time.monotonic() + HINT_SECONDS)', '_texts[pointer] = text'),
    ('scripts/addons_core/angelo_agent/grant_hints.py', 'shown', 'stored'): ('_owners[_last_region[0]] = (grant_focus._pointer(window), surface)',),
    ('scripts/addons_core/angelo_agent/hand_grab_stack.py', 'staged_blocker', 'across'): ('if obj.as_pointer() in checked:', 'if top.as_pointer() in walked:', 'pending.extend(source for source in particle_sources(obj) if source.as_pointer() not in walked)'),
    ('scripts/addons_core/angelo_agent/helper_wheel.py', '_Wheel.__init__', 'stored'): ('self.area, self.region = area.as_pointer(), region.as_pointer()', 'self.area, self.region = area.as_pointer(), region.as_pointer()', 'self.scene = context.window.scene.as_pointer()', 'self.screen = context.window.screen.as_pointer()', 'self.view_layer = context.window.view_layer.as_pointer()', 'self.window = context.window.as_pointer()'),
    ('scripts/addons_core/angelo_agent/helpers_save_continue.py', '_queue_outcome', 'stored'): ('_outcomes.append((kind, value, pointer))',),
    ('scripts/addons_core/angelo_agent/look_scan.py', '_animated', 'across'): ('if block.as_pointer() in seen:',),
    ('scripts/addons_core/angelo_agent/marble_frames.py', 'keep.__exit__', 'across'): ('self.entry.update(places=places, at=now, tip=tip,',),
    ('scripts/addons_core/angelo_agent/marble_frames.py', 'keep.__exit__', 'stored'): ('self.entry.update(places=places, at=now, tip=tip,',),
    ('scripts/addons_core/angelo_agent/program_collection_guard.py', 'validate_planned_collections', 'passed'): ('return exact_fence.check("planned_collections", key, lambda: _validate_planned_collections(scene, stage))',),
    ('scripts/addons_core/angelo_agent/program_context.py', 'paired_fence', 'stored'): ('_paired = (_window_key(window), settled) if window is not None else None',),
    ('scripts/addons_core/angelo_agent/providers_page_actions.py', 'sheet_default', 'passed'): ('grant_hints.answer_at((window.as_pointer(), left, region.y + y, width, height, "tab"), grant_guard.ticketed,',),
    ('scripts/addons_core/angelo_agent/render_region.py', '_open_render_view', 'across'): ("if 'FINISHED' in result and any(wid(w) not in before and live_windows.screenless(w)",),
    ('scripts/addons_core/angelo_agent/rigging_ops.py', 'ANGELO_OT_export_action_clips.<lambda@152:58>', 'stored'): ("filepath: StringProperty(subtype='FILE_PATH', update=lambda props, _ctx: clip_paths.invalidate(_SHOWN, props))",),
    ('scripts/addons_core/angelo_agent/rigging_ops.py', 'ANGELO_OT_export_action_clips.<lambda@158:30>', 'stored'): ("), default='GLB', update=lambda props, _ctx: clip_paths.invalidate(_SHOWN, props))",),
    ('scripts/addons_core/angelo_agent/rigging_ops.py', 'ANGELO_OT_export_action_clips.draw', 'stored'): ('offer = _SHOWN[key] = clip_paths.show_offer(_SHOWN[key], self.properties, self._theirs(context), "filepath", "format")',),
    ('scripts/addons_core/angelo_agent/rigging_ops.py', 'ANGELO_OT_export_action_clips.invoke', 'stored'): ('_SHOWN[self.properties.as_pointer()] = None',),
    ('scripts/addons_core/angelo_agent/scatter_paint_ui.py', 'ANGELO_OT_scatter_paint.invoke', 'stored'): ('self.region_pointer = context.region.as_pointer() if context.region is not None else 0',),
    ('scripts/addons_core/angelo_agent/scene_homes.py', 'home', 'across'): ('if collection.as_pointer() in own and _takes_objects(collection) and (usable is None or usable(collection)):',),
    ('scripts/addons_core/angelo_agent/sky_keyed.py', '_Keys.add', 'stored'): ('row = self.rows.setdefault((struct.as_pointer(), prop, index), (struct, prop, index, {}))',),
    ('scripts/addons_core/angelo_agent/studio_input.py', 'ANGELO_OT_studio_input.keyboard', 'passed'): ('grant_hints.answer_at(spot, self.activate, context, state, area, region, hit, # Its Tab then retakes it.',),
    ('scripts/addons_core/angelo_agent/view_capture.py', '_draw_all', 'passed'): ('offscreen = offscreens[(width, height)] = view_capture_pool.acquire_offscreen(', 'view_capture_pool.release_offscreen(offscreen, width, height, fresh=fresh, broken=failed,'),
}


def _key(finding):
    return finding.site.file, finding.scope, finding.kind


def check_baseline(findings, baseline=None):
    """Problems for ``findings`` no proof claimed: each one whose statement its entry does not list (one listed
    statement covers one finding), and each listed statement no finding has."""
    baseline = BASELINE if baseline is None else baseline
    left = {key: list(statements) for key, statements in baseline.items()}
    problems = []
    for finding in sorted(findings, key=lambda f: (f.site.file, f.site.line, f.site.column, f.site.occurrence)):
        listed = left.get(_key(finding), [])
        if finding.statement in listed:
            listed.remove(finding.statement)
        else:
            problems.append("unaudited " + finding.display())
    for key, statements in sorted(left.items()):
        for statement in statements:
            problems.append("stale baseline %s:%s %s %r (no such finding): remove it" % (key + (statement,)))
    return sorted(problems)


def emit(findings):
    """The BASELINE body for ``findings`` (every unproven finding), one entry per line."""
    listed = {}
    for finding in findings:
        listed.setdefault(_key(finding), []).append(finding.statement)
    return "\n".join("    (%r, %r, %r): %r," % (key + (tuple(sorted(statements)),))
                     for key, statements in sorted(listed.items()))
