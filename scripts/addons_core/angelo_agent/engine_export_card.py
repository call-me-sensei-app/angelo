# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's engine export report: the "Exported for <engine>" card (``card_host``).

A corner card, non-modal, opened by File > Export > Game Engine (``engine_export_ui``) once the file is written and
read back: the verdict, then what the engine's import does with the scene and what the read-back found different,
each rule once with how many times and where, problems first, notes folded. The same report the agent's
``angelo_engine_export`` returns (``engine_export``), translated; finding names are the scene's own. Copy Report
puts it on the clipboard as shown. The agent's export step opens it again from its row (Show Report, ``from_step``:
the rules grouped as the agent got them). Nothing in the scene changes. ``layout`` reads only the report it was given, so
it is host-tested with a fake view. doc/angelo/engine_export.rst.
"""

from . import card_kit as kit
from .engine_export_errors import STAGING_CLEANUP_FAILED, reason_for
from .engine_export_menu import GLYPH
from .engine_findings import EXAMPLES
from .engine_rules import DISPLAY
from .ui_text import iface_, list_join, n_
from .vrm_validate import VRM_CARD_FIXES, VRM_CARD_TITLES

KIND = "engine_export"
WIDTH = 460
TITLE = n_("Exported for {engine}")   # {engine}: Godot, Unity or Unreal Engine, never translated
FAILED_TITLE = n_("Engine export for {engine}")
SUBTITLE = n_("{file} was written with the engine's preset.")
UNPUBLISHED = n_("Export stopped before publication.")
PARTLY_PUBLISHED = n_("Some export files were published.")
AFFECTED_FILES = n_("Publication issue for {files}")
VERIFICATION = {"skipped": n_("Read-back was skipped."), False: n_("Read-back could not verify the file.")}
VERDICT = {"clean": ("done", n_("The file passed the checks")),
           "warnings": ("needs_you", n_("Written, with warnings")),
           "errors": ("failed", n_("Written, with problems the engine can't take")),
           "unverified": ("needs_you", n_("Written, verification incomplete")),
           "failed": ("failed", n_("Engine export failed"))}
NOTICE_KIND = {"error": "error", "warn": "warn", "info": "info"}   # i18n: notice kinds (ui_kit_status), never shown
WHERE = n_("First on {subject} (total: {count})")   # Not "{count} times": no counted form to agree with
WHERE_ONE = n_("On {subject}")
WHERE_COUNT = n_("Total: {count}")
WHERE_TAKE = n_("Take {take}")
WHERE_TAKE_ON = n_("{subject} in take {take}")
WHERE_TAKE_CHANNELS = n_("{subject} in take {take} ({channels})")
WHERE_TAKE_SLOT = n_("{subject} in take {take} (slot {slot})")
WHERE_NLA_TRACK = n_("NLA track {track} on {subject}")
MOTION_LIMIT = n_("Motion was compared at up to {count} offsets per take. Motion between those offsets can differ.")
NOTES = n_("Notes ({count})")
COPY, COPIED = n_("Copy Report"), n_("Copied")
SHOW_FOLDER = n_("Show in Folder")
CHECKED = n_("Read back and compared with the scene: axes and scale, bones and skin weights, normals, UV maps, "
             "shape keys, materials and clips.")
# One short title per finding code: the engine rules (engine_rules.RULES) and the read-back's (engine_reimport,
# engine_reimport_detail). test_native_engine_export keeps this complete.
TITLES = {
    "unit_scale": n_("Unit scale"), "transform_unapplied": n_("Armature transform not applied"),
    "collider_scale": n_("Collision shape scaled unevenly"), "leaf_bones": n_("Leaf bones added"),
    "armature_extra_root": n_("Armature read as an extra bone"), "root_bones": n_("More than one root bone"),
    "constraints_live": n_("Live constraints"), "actions_one_take": n_("Only one clip written"),
    "clip_outside_range": n_("Animation cut at the frame range"),
    "unreal_static_shape_keys": n_("Shape keys need an armature in Unreal"),
    "unreal_rigid_clips": n_("One clip for objects without an armature"),
    "action_unsaved": n_("Clip with no user"), "loop_name": n_("Looping clip without a loop name"),
    "smooth_modifier": n_("Shading modifier not applied"), "curve_no_surface": n_("Curve without faces"),
    "instancing_lost": n_("Copies written separately"), "hidden_exported": n_("Hidden objects written"),
    "absolute_paths": n_("Image paths of this computer"), "path_properties": n_("Paths in custom properties"),
    "collision_empty": n_("Collision empty"), "collision_unmatched": n_("Collision mesh without a render mesh"),
    "collision_foreign": n_("Collision names this engine doesn't read"), "influences": n_("Too many bone weights"),
    "suffix_numbered": n_("Suffix before a number"), "colour_space": n_("Image colour space"),
    "flipped_faces": n_("Flipped or inward faces"),
    "flipped_faces_skipped": n_("Face winding check skipped"),
    "roblox_mesh_triangles": n_("Mesh over Roblox 20,000-triangle limit"),
    "roblox_mesh_size": n_("Mesh over Roblox 2048-stud size limit"),
    "roblox_texture_resolution": n_("Texture resolution for Roblox Studio"),
    "roblox_file_size": n_("File over Roblox 20 MB upload limit"),
    "vrchat_tris_pc": n_("Hair over VRChat PC triangle advisory"),
    "vrchat_tris_quest": n_("Hair over VRChat Quest triangle advisory"),
    "vrchat_material_slots": n_("Many hair material slots for VRChat"),
    "vrchat_physbone_budget": n_("Hair physics chains over VRChat budget"),
    "vrchat_missing_uv": n_("Hair mesh missing UVs for VRChat"),
    "reimport_missing": n_("Objects missing from the file"), "reimport_extra": n_("Extra objects in the file"),
    "reimport_kind": n_("Objects arrive as another kind"), "reimport_parent": n_("Parent changed"),
    "reimport_bounds": n_("Size or place changed"), "reimport_units": n_("Units changed"),
    "reimport_facing": n_("Facing changed"), "reimport_bones": n_("Bones added or lost"),
    "reimport_weights": n_("Bone weights dropped"), "reimport_materials": n_("Materials changed"),
    "reimport_colour_space": n_("Image colour space changed"), "reimport_rotation": n_("Rotation changed"),
    "reimport_scale": n_("Scale changed"), "reimport_bone_rest": n_("Bone rest places changed"),
    "reimport_bone_axes": n_("Bone directions changed"), "reimport_bone_parent": n_("Bone parents changed"),
    "reimport_topology": n_("Vertex count changed"), "reimport_normals": n_("Smoothing changed"),
    "reimport_uv_maps": n_("UV maps lost"), "reimport_shape_keys": n_("Shape keys lost"),
    "reimport_shape_key_reach": n_("Shape keys move differently"), "reimport_animation_lost": n_("Animation lost"),
    "reimport_clip_length": n_("Clip length changed"), "reimport_pose": n_("Animation plays differently"),
    "reimport_clips": n_("Clips missing from the file"), "reimport_failed": n_("The file couldn't be read back"),
    "reimport_take_slot": n_("Take bindings missing from the file"),
    "reimport_take_slot_conflict": n_("FBX take binding verification incomplete"),
    "reimport_take_channel": n_("Take channels missing or changed"),
    "reimport_take_evidence": n_("Take motion verification incomplete"),
    "reimport_nla_track_skipped": n_("NLA tracks skipped in Actions mode"),
    "reimport_skipped": n_("Not read back in this mode"), "path_in_file": n_("Paths of this computer in the file"),
    "reimport_media_missing": n_("Texture data missing from the file"),
    "morph_channel_range": n_("Shape-key weights or deltas out of safe range"),
    "gltf_spec_check_error": n_("glTF 2.0 specification check failed"),
}
OTHER = n_("Other finding")
# What to do, one line per code (the rules' own fix, as a person reads it). test_native_engine_export keeps it complete.
FIXES = {
    "unit_scale": n_("Model at Unit Scale 1, or apply the scale before exporting"),
    "transform_unapplied": n_("Apply the armature's rotation and scale together with the meshes it deforms"),
    "collider_scale": n_("Apply the collision mesh's scale"),
    "leaf_bones": n_("Export without leaf bones (this export's preset does)"),
    "armature_extra_root": n_("Name the armature object Armature, with one root bone at the top of the scene"),
    "root_bones": n_("Parent every root bone under one root bone"),
    "constraints_live": n_("Bake the constraints into the animation (Bake Action, Visual Keying)"),
    "actions_one_take": n_("Export a take per action, or one file per action"),
    "clip_outside_range": n_("Widen the scene's frame range, or export a take per action (this preset does)"),
    "unreal_static_shape_keys": n_("Deform the mesh with an armature (one bone is enough), or import it as a "
                                   "skeletal mesh"),
    "unreal_rigid_clips": n_("Parent the moving objects to an armature, or export one file per clip"),
    "action_unsaved": n_("Keep the action in an NLA track or give it a fake user"),
    "loop_name": n_("End the clip's name with -loop to import it looping"),
    "smooth_modifier": n_("Apply the shading modifier"),
    "curve_no_surface": n_("Give the curve a bevel or extrusion, or convert it to a mesh"),
    "instancing_lost": n_("Share one mesh between the copies (Link Object Data)"),
    "hidden_exported": n_("Delete hidden objects you don't want in the engine, or export the selection"),
    "absolute_paths": n_("Pack the images, or export with image names only (this preset does)"),
    "path_properties": n_("Remove the custom properties that hold paths"),
    "collision_empty": n_("Replace the collision empty with a mesh of the same name"),
    "collision_unmatched": n_("Name the collision mesh after its render mesh (UCX_<mesh>)"),
    "collision_foreign": n_("Rename it for this engine's collision names, or hide it"),
    "influences": n_("Limit each vertex to the engine's bone weights and normalize"),
    "suffix_numbered": n_("Rename it so the suffix ends the name"),
    "colour_space": n_("Set the image's colour space (sRGB for colour, Non-Color for data)"),
    "flipped_faces": n_("Recalculate face normals outward (Edit Mode > Mesh > Normals > Recalculate Outside)"),
    "flipped_faces_skipped": n_("Inspect face orientation in Viewport Overlays > Face Orientation, or decimate before export"),
    "roblox_mesh_triangles": n_("Decimate the mesh below 20,000 triangles or split it into separate MeshParts"),
    "roblox_mesh_size": n_("Scale the mesh below 573 m (2048 studs) per axis or split it into pieces"),
    "roblox_texture_resolution": n_("Resize textures to 1024x1024 px for SurfaceAppearance (max 8000x8000 px upload)"),
    "roblox_file_size": n_("Reduce triangles or texture resolution so the exported .glb or .fbx stays under 20 MB"),
    "vrchat_tris_pc": n_("Run Optimize Hair Strands to lower triangles for VRChat PC"),
    "vrchat_tris_quest": n_("Build a lower-poly Quest LOD with Optimize Hair Strands if targeting Quest"),
    "vrchat_material_slots": n_("Merge hair materials into one atlas slot and keep accessories separate"),
    "vrchat_physbone_budget": n_("Re-run Auto-Rig Hair with a smaller Bone Budget to cluster thin strands"),
    "vrchat_missing_uv": n_("Run Rectify Hair Strip UVs before exporting for VRChat"),
    "reimport_missing": n_("Check that these objects are in the view layer and of a kind the format writes"),
    "reimport_extra": n_("The file has objects the scene doesn't: check hidden helpers"),
    "reimport_kind": n_("Give meshes faces, or expect empties in the engine"),
    "reimport_parent": n_("Check the parenting of these objects"),
    "reimport_bounds": n_("Apply object transforms, or check the unit scale"),
    "reimport_units": n_("Check the unit scale and the exporter's scale options"),
    "reimport_facing": n_("Check the forward and up axes"),
    "reimport_bones": n_("Export without leaf bones and with every bone"),
    "reimport_weights": n_("Limit each vertex to the engine's bone weights and normalize"),
    "reimport_materials": n_("Check the material slots of these objects"),
    "reimport_colour_space": n_("Set the image's colour space (sRGB for colour, Non-Color for data)"),
    "reimport_rotation": n_("Apply the object's rotation, or check the axes"),
    "reimport_scale": n_("Apply the object's scale, or check the unit scale"),
    "reimport_bone_rest": n_("Apply the armature's transform and check its rest pose"),
    "reimport_bone_axes": n_("Engines don't draw bones: only retargeting tools read their roll"),
    "reimport_bone_parent": n_("Check the bone hierarchy"),
    "reimport_topology": n_("Usually split vertices for hard edges or UV seams: nothing to do"),
    "reimport_normals": n_("Mark sharp edges or set the shading you want, then export again"),
    "reimport_uv_maps": n_("Keep the UV maps the engine needs"),
    "reimport_shape_keys": n_("Apply modifiers that remove shape keys, or keep the keys on the base mesh"),
    "reimport_shape_key_reach": n_("Check the shape keys' relative key and values"),
    "reimport_animation_lost": n_("Give the clip a user (active action or NLA) before exporting"),
    "reimport_clip_length": n_("Check the clip's frame range"),
    "reimport_pose": n_("Bake constraints and drivers into the clip, then export again"),
    "reimport_clips": n_("Give every clip a user (active action or NLA)"),
    "reimport_take_slot": n_("Check that each object or data-block in the take has a keyed action slot"),
    "reimport_take_slot_conflict": n_("Use one action slot per owner in each FBX take"),
    "reimport_take_channel": n_("Check the affected animation channels in the source and the export"),
    "reimport_take_evidence": n_("Compare the affected take in the target engine"),
    "reimport_nla_track_skipped": n_("Bake the affected track to one action and use a single strip"),
    "reimport_failed": n_("Export again; if it repeats, report it"),
    "reimport_skipped": n_("Switch to Object Mode and export again to check the file"),
    "path_in_file": n_("Export with image names only, or pack the images"),
    "reimport_media_missing": n_("Supply the textures to the engine or export a format that includes them"),
    "morph_channel_range": n_("Keep morph weights within [0, 1] (or apply dyadic unit scaling) and bound vertex deltas"),
    "gltf_spec_check_error": n_("Fix or sanitize the reported glTF 2.0 specification errors before shipping"),
}


_WINDING_BLOCKER_FIXES = {
    "negative_scale": n_("Apply object scale first (Ctrl+A > Scale), then recalculate normals outward"),
    "custom_normals": n_("Clear custom split normals or fix winding in Edit Mode (Mesh > Normals > Recalculate Outside)"),
    "modifier_generated": n_("Check modifiers that flip or generate geometry (Mirror, Solidify), or fix the base mesh"),
    "shared_mesh": n_("Make the mesh single-user or fix face winding on the shared mesh in Edit Mode"),
    "linked_or_override": n_("Fix face winding in the linked source file"),
    "non_orientable": n_("Split or repair the non-orientable surface in Edit Mode before recalculating normals"),
}
WINDING_COUNTS = n_("{faces} affected faces across {shells} inward shells")
WINDING_FACES_ONLY = n_("{faces} affected faces")


def groups(report):
    """One group per rule and severity, with its count and examples of affected takes or tracks, errors first."""
    found = {}
    listed = report.get("grouped")
    for finding in listed if listed is not None else report["preflight"]["findings"] + report["readback"]["findings"]:
        key = (finding["code"], finding["severity"])
        group = found.setdefault(key, {"code": finding["code"], "severity": finding["severity"], "count": 0,
                                       "subject": finding["subject"]})
        group["count"] += finding.get("count", 1)
        group["subject"] = group["subject"] or finding["subject"]
        if listed is not None:
            examples = finding.get("animation_examples", ())
            if finding.get("winding_detail") and not group.get("winding_detail"):
                group["winding_detail"] = finding["winding_detail"]
        else:
            facts = finding.get("facts") or {}
            examples = (dict(facts, subject=finding["subject"]),) if facts.get("take") or facts.get("track") else ()
            if finding["code"] == "flipped_faces":
                w = group.setdefault("winding", {"faces": 0, "shells": 0, "blocker": None})
                w["faces"] += int(facts.get("flipped_faces", 0)) + int(facts.get("inward_faces", 0))
                w["shells"] += int(facts.get("inward_shells", 0))
                if facts.get("fix_blocker") and w["blocker"] is None:
                    w["blocker"] = facts["fix_blocker"]
        for example in examples:
            if example.get("take") or example.get("track"):
                shown = group.setdefault("animation_examples", [])
                if len(shown) < EXAMPLES:
                    shown.append({key: example.get(key) for key in ("subject", "take", "channels", "slot", "track")})
    rank = {"error": 0, "warn": 1, "info": 2}
    return sorted(found.values(), key=lambda group: (rank.get(group["severity"], 3), group["code"]))


DECODED_BUDGET_LINE = n_("Decoded runtime footprint: {tris} tris · {anim_mb} MiB anim")
ARTIFACT_SHA_LINE = n_("Artifact SHA-256: #{sha}")


def _status_telemetry(report):
    lines = []
    budget = report.get("decoded_budget")
    if isinstance(budget, dict):
        anim_mb = ((budget.get("animation_memory") or {}).get("decoded_mb", 0.0))
        lines.append(iface_(DECODED_BUDGET_LINE, tris=int(budget.get("triangles", 0)), anim_mb=anim_mb))
    sha = report.get("artifact_sha256")
    if isinstance(sha, str) and len(sha) >= 8:
        lines.append(iface_(ARTIFACT_SHA_LINE, sha=sha[:12]))
    return lines


def _where(group):
    if group["count"] > 1:
        return iface_(WHERE, count=group["count"], subject=group["subject"]) if group["subject"] else \
            iface_(WHERE_COUNT, count=group["count"])
    return iface_(WHERE_ONE, subject=group["subject"]) if group["subject"] else ""


def _finding_lines(group):
    lines = []
    if examples := group.get("animation_examples"):
        for example in examples:
            take, subject = example["take"], example["subject"]
            if example["track"]:
                lines.append(iface_(WHERE_NLA_TRACK, track=example["track"], subject=subject))
            elif subject and example["slot"]:
                lines.append(iface_(WHERE_TAKE_SLOT, take=take, subject=subject, slot=example["slot"]))
            elif subject and example["channels"]:
                lines.append(iface_(WHERE_TAKE_CHANNELS, take=take, subject=subject,
                                    channels=list_join(example["channels"])))
            elif subject:
                lines.append(iface_(WHERE_TAKE_ON, take=take, subject=subject))
            else:
                lines.append(iface_(WHERE_TAKE, take=take))
        if group["count"] > 1:
            lines.append(iface_(WHERE_COUNT, count=group["count"]))
    elif where := _where(group):
        lines.append(where)
    winding = group.get("winding")
    if winding and winding["faces"] > 0:
        if winding["shells"] > 0:
            lines.append(iface_(WINDING_COUNTS, faces=winding["faces"], shells=winding["shells"]))
        else:
            lines.append(iface_(WINDING_FACES_ONLY, faces=winding["faces"]))
    elif detail := group.get("winding_detail"):
        lines.append(detail)
    blocker = winding.get("blocker") if winding else None
    fix = (_WINDING_BLOCKER_FIXES.get(blocker) if blocker else None) or FIXES.get(group["code"]) or VRM_CARD_FIXES.get(group["code"])
    if fix:
        lines.append(iface_(fix))
    return lines


class EngineExportCard(kit.BaseCard):
    kind, priority, modal, cancel_action, outside_dismisses = KIND, 40, False, "close", False

    def __init__(self, report, file_name, folder=None):
        """``folder``: where the person's file is (Show in Folder); the agent's report never carries it."""
        self.report, self.file_name, self.folder = report, file_name, folder
        self.notes_open, self.copied = False, False

    def _publication_text(self):
        if self.file_name:
            if self.report.get("format") == "PROCEDURAL":
                return iface_("Saved {file} with the active take and runtime source.", file=self.file_name)
            if self.report.get("format") in ("VRM", "VRM0", "VRMA"):
                if self.report.get("format") == "VRMA":
                    if self.report.get("verified") is True and self.report.get("verdict") != "errors":
                        return iface_("Saved {file} as verified VRM Animation (.vrma).", file=self.file_name)
                    return iface_("Saved {file} as VRM Animation (.vrma).", file=self.file_name)
                ver = "1.0" if self.report.get("format") == "VRM" else "0.x"
                if self.report.get("verified") is True and self.report.get("verdict") != "errors":
                    return iface_("Saved {file} as verified VRM {ver}.", file=self.file_name, ver=ver)
                return iface_("Saved {file} as VRM {ver}.", file=self.file_name, ver=ver)
            return iface_(SUBTITLE, file=self.file_name)
        if names := self.report.get("left_published"):
            return iface_(AFFECTED_FILES, files=list_join(names))
        return iface_(PARTLY_PUBLISHED if self.report.get("published") else UNPUBLISHED)

    def _title(self):
        fmt = self.report.get("format")
        tgt = self.report.get("target")
        if fmt in ("VRM", "VRM0", "VRMA") and tgt not in DISPLAY:
            label = "VRM Animation" if fmt == "VRMA" else ("VRM 1.0" if fmt == "VRM" else "VRM 0.x")  # i18n: format names
            return iface_(FAILED_TITLE if self.report["verdict"] == "failed" else TITLE, engine=label)
        return iface_(FAILED_TITLE if self.report["verdict"] == "failed" else TITLE,
                      engine=DISPLAY[tgt])

    def version(self):
        return (self.notes_open, self.copied)

    def layout(self, view, region_w, region_h, scale, ui):
        from .update_card import corner_plan

        def plan(size):   # Taller than the 3D view: the findings scroll, at full size (corner_plan's margins).
            builder = self._build(view, size, region_w, ui)
            builder.limit(region_h - 30 * size)
            return corner_plan(builder, region_w, region_h)
        return kit.fit(plan, region_w, region_h, scale)

    def _build(self, view, scale, region_w, ui):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=22)
        top = b.y
        b.icon(GLYPH, b.pad, b.y, 40)
        text_x = b.pad + 54 * scale
        text_w = b.width - text_x - b.pad - 24 * scale
        b.paragraph(self._title(), 17, kit.TEXT, x=text_x, width=text_w, leading=1.3)
        b.paragraph(self._publication_text(), 12.5, kit.MUTED, x=text_x, width=text_w, leading=1.45)
        b.y = max(b.y, top + 40 * scale) + 12 * scale
        kind, label = VERDICT[self.report["verdict"]]
        b.chip(kind, iface_(label))
        for line in self._status_text():
            b.paragraph(line, 12.5, kit.MUTED, leading=1.45)
        b.gap(12)
        b.scroll_begin("findings")
        found = groups(self.report)
        problems = [group for group in found if group["severity"] in {"error", "warn"}]
        notes = [group for group in found if group["severity"] not in {"error", "warn"}]
        if not found and self.report.get("verified") is True:
            if self.report.get("format") == "PROCEDURAL":
                label = n_("Verified the archive and motion data. Follow README.txt to bind the player to your rig.")
            elif self.report.get("format") == "VRMA":
                label = n_("Verified VRMA 1.0 binary container, humanoid animation tracks, expressions and LookAt.")
            elif self.report.get("format") in ("VRM", "VRM0"):
                label = n_("Verified VRM binary container, humanoid bone mapping, expressions, MToon shaders and spring bones.")
            else:
                label = CHECKED
            b.paragraph(iface_(label), 12.5, kit.MUTED, leading=1.45)
        for group in problems + (notes if self.notes_open else []):
            title = TITLES.get(group["code"]) or VRM_CARD_TITLES.get(group["code"]) or OTHER
            b.notice(NOTICE_KIND.get(group["severity"], "info"), iface_(title),
                     "\n".join(_finding_lines(group)))
            b.gap(8)
        if notes:
            b.disclosure("notes", iface_(NOTES, count=len(notes)), self.notes_open)
        b.scroll_end()
        b.gap(14)
        b.buttons([("folder", None, iface_(SHOW_FOLDER), "secondary", self.folder is not None),
                   ("copy", None, iface_(COPIED if self.copied else COPY), "secondary", True)])
        b.close_button("close")
        return b

    def text(self):
        """The report as shown, for the clipboard."""
        lines = [self._title(), self._publication_text()]
        lines.extend((iface_(VERDICT[self.report["verdict"]][1]), *self._status_text(), ""))
        for group in groups(self.report):
            mark = {"error": "x", "warn": "!"}.get(group["severity"], "i")
            title = TITLES.get(group["code"]) or VRM_CARD_TITLES.get(group["code"]) or OTHER
            lines.append("[%s] %s" % (mark, iface_(title)))
            lines.extend("    " + line for line in _finding_lines(group))
        return "\n".join(lines)

    def _status_text(self):
        reason = reason_for(self.report.get("phase"), self.report.get("published"))
        verification = VERIFICATION.get(self.report.get("verified"))
        cleanup = self.report.get("cleanup_error")
        lines = [iface_(line) for line in (reason, cleanup, verification) if line]
        if limit := (self.report.get("readback") or {}).get("motion_sample_offsets"):
            lines.append(iface_(MOTION_LIMIT, count=limit))
        lines.extend(_status_telemetry(self.report))
        return lines

    def act(self, action, value, host):
        if action in {"close", "dismiss"}:
            host.close("closed")
            return
        if action == "notes":
            self.notes_open = not self.notes_open
        elif action == "folder" and self.folder is not None:
            import bpy
            bpy.ops.wm.path_open(filepath=self.folder)
        elif action == "copy":
            import bpy
            bpy.context.window_manager.clipboard = self.text()
            self.copied = True

            def copied_ends():   # Returns None: the timer ends (a tuple made Blender report an error).
                self.copied = False
                host.redraw()
            host.after(2.0, copied_ends)
        if action != "copy":
            self.copied = False
        host.redraw()


def from_step(result, context, controller=None):
    """The card for an agent's ``angelo_engine_export`` step (``step_reports``), from the report its result carries:
    each rule's code, severity, count and examples (``engine_export.for_agent``). Show in Folder opens the file's
    folder in the chat workspace while the file is there. Return None when the result carries no report."""
    import os
    if result.get("target") not in DISPLAY or result.get("verdict") not in VERDICT:
        return None
    grouped = []
    for part in ("preflight", "readback"):
        for rule in (result.get(part) or {}).get("rules") or ():
            if isinstance(rule, dict) and rule.get("code") and rule.get("severity"):
                examples = [example for example in (rule.get("examples") or ()) if isinstance(example, dict)]
                entry = {"code": rule["code"], "severity": rule["severity"], "count": int(rule.get("count", 1)),
                         "subject": examples[0].get("subject") if examples else None,
                         "animation_examples": examples}
                if rule["code"] in {"flipped_faces", "flipped_faces_skipped"} and examples and examples[0].get("found"):
                    entry["winding_detail"] = examples[0]["found"]
                grouped.append(entry)
    output = str(result.get("output") or "")
    names = result.get("left_published")
    left = [name for name in names if isinstance(name, str) and name] if isinstance(names, (list, tuple)) else []
    root = getattr(getattr(controller, "files", None), "root", None)
    folder = None
    if root and output:   # Only a file inside the workspace: the transcript's path is never trusted further.
        base = os.path.realpath(str(root))
        path = os.path.realpath(os.path.join(base, *output.split("/")))
        if path.startswith(base + os.sep) and os.path.isfile(path):
            folder = os.path.dirname(path)
    verified = result.get("verified", "skipped")
    verdict = result["verdict"]
    if verdict == "clean" and verified is not True:
        verdict = "unverified"
    cleanup = result.get("cleanup_error")
    return EngineExportCard({"target": result["target"], "verdict": verdict, "grouped": grouped,
                             "format": result.get("format"),
                             "published": result.get("published", bool(output or left)), "verified": verified,
                             "readback": {"motion_sample_offsets": (result.get("readback") or {}).get(
                                 "motion_sample_offsets")},
                             "left_published": left,
                             "cleanup_error": cleanup if cleanup == STAGING_CLEANUP_FAILED else None,
                             "phase": result.get("phase")}, output.rsplit("/", 1)[-1], folder)
