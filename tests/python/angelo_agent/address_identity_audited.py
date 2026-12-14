# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One proof per source occurrence. Relocating or changing a statement requires reviewing its proof."""

from dataclasses import dataclass

from address_identity_reading import Site


@dataclass(frozen=True, slots=True)
class Proof:
    site: Site
    scope: str
    kind: str
    detail: str
    statement: str
    reason: str


def check_proofs(findings, proofs):
    claims, problems = {}, []
    for proof in proofs:
        if proof.site in claims:
            problems.append("duplicate proof claim at " + proof.site.location())
        claims[proof.site] = proof
    matched = set()
    for finding in findings:
        proof = claims.get(finding.site)
        if finding.site in matched:
            problems.append("duplicate finding at " + finding.site.location())
        matched.add(finding.site)
        if proof is None:
            problems.append("unaudited " + finding.display())
        elif (proof.scope, proof.kind, proof.detail, proof.statement) != (
                finding.scope, finding.kind, finding.detail, finding.statement):
            problems.append("changed occurrence at " + finding.site.location())
        elif len(proof.reason.strip()) <= 40:
            problems.append("missing proof at " + finding.site.location())
    problems.extend("stale proof at " + site.location() for site in sorted(claims.keys() - matched))
    return sorted(problems)

MAIN = ("The Main address is kept with the document token. A reused Main address keeps its residue unresolved "
        "because retire_native_residue_after_load requires both values to change.")
RNA = ("Compiled StructRNA is static for the process. Struct.is_runtime is checked before caching or lookup, "
       "and _current drops all four caches when the declaration generation changes.")
MOVED = ("The cache uses the ID type and session UID as its key. The address acts only as a change detector "
         "and triggers invalidation if memfile Undo moves the same ID.")
LAYOUT = ("The loaded file's workspace structs are allocated while the old file's workspaces still exist. "
          "Address equality only tests whether those very allocations survived this file load.")
CHECK = ("The path memo lives for one stage admission check. The guard inspects each path segment's RNA "
         "callback metadata before resolution and rejects paths that could dispatch Python.")
STRINGS = ("The privacy cleaner drains strings() into a list for each item before _clean_one writes anything. "
           "The seen table stays inside that synchronous traversal over the item's own structs.")
WINDOW = ("The live window supplies the address for this call, and wm_window_free erases its native authority "
          "record with BPY_angelo_guard_forget_window before freeing the window.")
NODE_COPY = ("Both digests use one exact read fence after the copy is built, before any removal; "
             "the two digests are compared immediately.")
DECLARATION = ("The key identifies a StructRNA within its native declaration generation. exact_fence.check "
               "drops the memo at the end of the guarded read, and registration or removal advances the generation.")
DECLARATION_MEMO = ("declaration_memo() is thread-local and cleared in finally at the end of one synchronous read "
                    "span; runtime StructRNA keys pair the address with exact_fence.declaration_generation() after "
                    "_angelo_registered_group(rna).")
OPERATOR_PROPS = ("OperatorProperties has no session_uid; _SHOWN holds an open file browser's offer from invoke() "
                  "until execute() or cancel() pops it, and BrowserOffer verifies selection and file stamps.")
OPERATOR_FORM = ("OperatorProperties has no session_uid; invoke() clears or binds this dialog's route and cancel() "
                 "or execute() pops it before enforce_binding validates the secret's route and issuer.")


def addon(file, line, column, scope, kind, detail, statement, reason, *, occurrence=1):
    return Proof(Site("scripts/addons_core/angelo_agent/" + file + ".py", line, column, occurrence),
                 scope, kind, detail, statement, reason)


AUDITED = (
    addon("approval_arming", 59, 13, "window_state", "passed", "angelo_guard_twin.window_state(window)",
          "state = reader(live.as_pointer()) if live is not None else None", WINDOW),
    addon("card_host_input", 80, 13, "_cover", "passed", "angelo_guard_twin.cover(window)",
          'authority.GUARD.cover(window.as_pointer(), "card", rect, region.as_pointer()) # C keys by address.',
          WINDOW),
    addon("card_host_cover", 28, 13, "_clear_after_script.clear_cover", "passed", "angelo_guard_twin.cover(window)",
          'grant_guard._authority().GUARD.cover(window.as_pointer(), "card", None, region.as_pointer())', WINDOW),
    addon("connection_form", 276, 5, "new_connection_key_source_changed", "stored", "item of _form_key_sources",
          "_form_key_sources[token] = current", OPERATOR_FORM),
    addon("connection_form", 288, 5, "new_connection_api_key_changed", "stored", "item of _form_bindings",
          "_form_bindings[token] = form_route_of(self)", OPERATOR_FORM),
    addon("connection_form", 331, 9, "api_key_bind_target", "stored", "item of _form_bindings",
          "_form_bindings[token] = credential_binding.provider_route(mode)", OPERATOR_FORM),
    addon("connection_form", 347, 9, "api_key_changed", "stored", "item of _form_bindings",
          '_form_bindings[token] = credential_binding.provider_route(mode) if mode in {"codex_api", "claude_api"} else None',
          OPERATOR_FORM),
    addon("flow_menu_guard", 37, 17, "_cover", "passed", "angelo_guard_twin.cover(window)",
          "authority.GUARD.cover(win_ptr, SURFACE, rect) # C keys by address, read now.", WINDOW),
    addon("flow_menu_guard", 39, 17, "_cover", "passed", "angelo_guard_twin.cover(window)",
          "authority.GUARD.cover(win_ptr, SURFACE, rect, region.as_pointer())", WINDOW),
    addon("flow_menu_guard", 81, 21, "closed", "passed", "angelo_guard_twin.consent_regions(window)",
          "guard.consent_regions(window.as_pointer(), SURFACE, (), region.as_pointer())", WINDOW),
    addon("exact_fence", 209, 9, "table", "stored", "item of memo.tables",
          "found = memo.tables[key] = build(rna)",
          "Only registered groups use an address. It is keyed with the native declaration generation, "
          "and the table is discarded before a view-layer cache rebuild or when the callback-free fence ends."),
    addon("grant_guard", 440, 9, "canvas_regions", "passed", "angelo_guard_twin.consent_regions(window)",
          "grant_authority.GUARD.consent_regions(window.as_pointer(), surface, tuple(regions), region.as_pointer())",
          WINDOW),
    addon("node_copy", 130, 23, "copy_node", "across", "digest(node)",
          "matches = digest(node) == digest(source)", NODE_COPY),
    addon("node_copy", 130, 39, "copy_node", "across", "digest(source)",
          "matches = digest(node) == digest(source)", NODE_COPY),
    addon("pixel_art_export", 248, 67, "ANGELO_OT_pixel_art_export.<lambda@248:47>", "stored",
          "sibling_files.invalidate fills shown",
          "update=lambda props, _ctx: sibling_files.invalidate(_SHOWN, props))", OPERATOR_PROPS),
    addon("pixel_art_export", 256, 70, "ANGELO_OT_pixel_art_export.<lambda@256:50>", "stored",
          "sibling_files.invalidate fills shown",
          "update=lambda props, _ctx: sibling_files.invalidate(_SHOWN, props))", OPERATOR_PROPS),
    addon("pixel_art_export", 302, 9, "ANGELO_OT_pixel_art_export.draw", "stored", "item of _SHOWN",
          "offer = _SHOWN[key] = sibling_files.show_offer(_SHOWN[key], self.properties, self._theirs(),",
          OPERATOR_PROPS),
    addon("pixel_art_export", 325, 9, "ANGELO_OT_pixel_art_export.invoke", "stored", "item of _SHOWN",
          "_SHOWN[self.properties.as_pointer()] = None", OPERATOR_PROPS),
    addon("program_commit_scope", 105, 9, "CommitScope.__init__", "stored", "attribute self.main_pointer",
          "self.document, self.main_pointer = preparation.document, current_main_pointer()", MAIN),
    addon("program_custom_values", 49, 12, "default_group_value", "passed", "exact_fence.check(key)",
          'return exact_fence.check("property_group_default", key, lambda: _default_group_value(rna))', DECLARATION),
    addon("program_custom_values", 131, 9, "GroupStorage._members", "stored", "item of self._members_by_address",
          "self._members_by_address[address] = members",
          "_Walk owns GroupStorage for one guarded _rna_values call. _angelo_group_member classifies the raw keys "
          "of live IDProperty groups before ordinary RNA reads could repair incompatible backing storage."),
    addon("program_custom_values", 155, 21, "GroupStorage.is_default", "stored", "item of defaults",
          "defaults[ancestor] = False",
          "The ancestors on the stack are allocated child groups of the same guarded _rna_values walk. "
          "_angelo_walk_pointer follows their existing owned storage and the defaults table dies with the walk."),
    addon("program_custom_values", 158, 17, "GroupStorage.is_default", "stored", "item of defaults",
          "defaults[address] = True",
          "This completed group's result is reused only within the owning _rna_values walk. The guarded read "
          "keeps its IDProperty storage live, and neither the address nor the defaults table leaves the walk."),
    addon("program_dependencies", 182, 17, "_visit", "stored", "setdefault of walk.struct_ordinals",
          "known = walk.struct_ordinals.setdefault((value.as_pointer(), rna.identifier), ordinal)",
          "The embedded struct address is held only by _rna_values during its callback-free read fence; it emits ordinals."),
    addon("rigging_ops", 152, 78, "ANGELO_OT_export_action_clips.<lambda@152:58>", "stored",
          "sibling_files.invalidate fills shown",
          "filepath: StringProperty(subtype='FILE_PATH', update=lambda props, _ctx: clip_paths.invalidate(_SHOWN, props))",
          OPERATOR_PROPS),
    addon("rigging_ops", 158, 50, "ANGELO_OT_export_action_clips.<lambda@158:30>", "stored",
          "sibling_files.invalidate fills shown",
          "), default='GLB', update=lambda props, _ctx: clip_paths.invalidate(_SHOWN, props))",
          OPERATOR_PROPS),
    addon("rigging_ops", 192, 9, "ANGELO_OT_export_action_clips.draw", "stored", "item of _SHOWN",
          'offer = _SHOWN[key] = clip_paths.show_offer(_SHOWN[key], self.properties, self._theirs(context), "filepath", "format")',
          OPERATOR_PROPS),
    addon("rigging_ops", 206, 9, "ANGELO_OT_export_action_clips.invoke", "stored", "item of _SHOWN",
          "_SHOWN[self.properties.as_pointer()] = None", OPERATOR_PROPS),
    addon("rna_fields", 79, 13, "property_declarations", "stored", "item of tables",
          "is_reg = tables[rg_key] = bool(_angelo_registered_group(rna))", DECLARATION_MEMO),
    addon("rna_fields", 95, 9, "property_declarations", "stored", "item of tables",
          "found = tables[key] = _effective_declarations(rna)", DECLARATION_MEMO),
    addon("rna_fields", 101, 12, "registered_group", "passed", "exact_fence.check(key)",
          'return exact_fence.check("registered_group", key, lambda: _angelo_registered_group(rna))', DECLARATION),
    addon("rna_schema", 112, 9, "_type_facts", "stored", "module name _TYPES",
          "_TYPES = (compiled, frozenset(open_types), {key: tuple(value) for key, value in children.items()})", RNA),
    addon("rna_schema", 201, 5, "_schema", "stored", "item of _SCHEMAS",
          "found = _SCHEMAS[pointer] = (everything, pointers, tuple(", RNA),
    addon("rna_schema", 219, 9, "descends", "stored", "item of _DESCENDS",
          "found = _DESCENDS[key] = _is_open(rna.identifier) or reaches(rna.identifier, depth)", RNA),
    addon("scene_queries", 78, 5, "_identity", "passed", "scene_queries._observe_identity(pointer)",
          "_observe_identity(type(value).__name__, _uid(value), _pointer(value))", MOVED),
    addon("stage_paths", 86, 17, "Paths.crossed", "stored", "item of self.memo",
          "self.memo[key] = _landing(start, path[:cut])", CHECK),
    addon("stage_paths", 225, 42, "check", "across", "structs",
          "if _runs_python(start, path, structs, decls):", CHECK),
    addon("timer_jobs", 141, 5, "_load_pre", "stored", "item of _state",
          '_state["layout"] = _layout() # Nothing ends here: the load may still fail and keep everything.', LAYOUT),
    addon("worker_merge_strings", 78, 12, "strings", "across", "elements",
          "if pointer in seen: # a node modifier's ``properties`` (its inputs).", STRINGS),
)
