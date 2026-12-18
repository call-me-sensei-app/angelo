# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Translated report and tooltip templates for Quick Helpers refusals."""

from .ui_text import iface_, n_, plural_, rpt_

REFUSALS = {
    "object_names_json": n_("Objects must be a JSON array of object names"),
    "object_not_in_scene": n_("No object named {name} in the current scene"),
    "object_ambiguous": n_("More than one object named {name} in the current scene"),
    "object_outside_layer": n_("{name} is outside the current view layer"),
    "read_only_data": n_("{name} is linked or read-only"),
    "library_override": n_("{name} is a library override"),
    "controlled_transform": n_("{name} has a constraint, animation or rigid body controlling its transform"),
    "transform_locked": n_("{name} has transform locks that prevent this change"),
    "unsupported_parent": n_("{name} has a bone, vertex or other unsupported parent type"),
    "singular_transform": n_("{name} has a singular transform. Check for zero scale"),
    "no_evaluated_points": n_("{name} has no evaluated geometry to measure"),
    "nonfinite_geometry": n_("{name} has non-finite evaluated geometry"),
    "set_down_support": n_("Choose Surface or Floor for Set Down"),
    "set_down_no_objects": n_("Select the objects to set down"),
    "set_down_geometry_type": n_("{name} has geometry Set Down cannot measure as a mesh"),
    "set_down_hidden_instances": n_("Show {name} in the view layer to measure its instances"),
    "set_down_no_geometry": n_("{name} has no evaluated geometry in its assembly"),
    "set_down_verify": n_("Set Down restored the objects because {name} did not move as an assembly"),
    "set_down_support_changed": n_("Set Down restored the objects because support {name} changed during placement"),
    "origin_no_objects": n_("Select the objects whose origin moves"),
    "origin_no_selection": n_("Select points in Edit Mode to put the origin at them"),
    "origin_object_no_selection": n_("{name} needs selected points in Edit Mode"),
    "origin_object_type": n_("Place Origin needs a mesh or a non-instancing empty. Check {name}"),
    "origin_shared_mesh": n_("{name} shares its mesh. Make it single-user to move its origin"),
    "origin_modifier": n_("The {modifier} modifier on {name} may change shape if its origin moves"),
    "origin_dependency": n_("{dependent} depends on the origin or transform of {name}"),
    "origin_child_outside_layer": n_("Cannot preserve {dependent}, a child of {name}, outside the current view layer"),
    "origin_mode": n_("Place Origin could not switch modes to edit mesh data"),
    "origin_precision": n_("The new origin would lose mesh or shape-key detail on {name}"),
    "origin_verify": n_("Place Origin restored the objects because it could not preserve {name}"),
    "line_up_target": n_("Choose the active object, cursor or world origin for Line Up"),
    "line_up_active": n_("Line Up to the active object needs one. Click it last"),
    "line_up_match_active": n_("Matching rotation or scale needs an active object"),
    "line_up_no_axes": n_("Choose an axis to line up on, or rotation or scale to match"),
    "line_up_no_movers": n_("Select objects that can move without carrying the active target"),
    "assembly_hidden_instances": n_("Show {name} in the view layer to measure its assembly"),
    "line_up_shear": n_("The requested rotation or scale would shear {name} in its parent space"),
    "line_up_verify": n_("Line Up restored the objects because it could not align or preserve {name}"),
    "distribute_no_movers": n_("Distribute needs three or more independently movable objects"),
    "distribute_verify": n_("Distribute restored the objects because {name} did not move as planned"),
    "mirror_options": n_("Choose a mirror axis, center and method"),
    "mirror_active": n_("Mirror across the active object needs one. Click it last"),
    "mirror_no_objects": n_("Select the meshes to mirror and, when needed, the mirror center"),
    "mirror_object_type": n_("Mirror Across needs a mesh in Object Mode. Check {name}"),
    "mirror_singular": n_("The mirror center has a singular transform. Check for zero scale"),
    "mirror_copy_modifier": n_("Apply or remove the {modifier} modifier on {name} before making a mirrored copy"),
    "mirror_copy_children": n_("{name} has children. Select meshes without children to mirror separately, or use Live Mirror on the parent"),
    "mirror_copy_instances": n_("{name} makes instances that a mirrored mesh copy cannot preserve"),
    "mirror_key_drivers": n_("The shape keys on {name} have drivers that may change a mirrored copy"),
    "mirror_no_collection": n_("{name} has no collection in the current scene"),
    "mirror_copy_verify": n_("The mirrored copy of {name} did not preserve the reflected geometry"),
    "modifier_no_meshes": n_("Select meshes to add a modifier to"),
    "modifier_add_failed": n_("Could not add a modifier to {name}"),
    "solidify_collapsed": n_("{name} has a collapsed transform. Solidify needs nonzero thickness in world space"),
    "smooth_by_angle_unavailable": n_("Smooth by Angle is unavailable in the current context"),
    "no_points": n_("Nothing to measure. The object has no points"),
    "origin_where": n_("Choose Bottom, Center, Selected Points, 3D Cursor or World Origin"),
    "invalid_axis": n_("Choose X, Y or Z"),
    "invalid_anchor": n_("Choose Lowest, Center, Highest or Origin"),
    "tidy_steps": n_("Choose a supported Tidy Mesh step"),
    "tidy_distance": n_("The merge distance is above 0 and at most 1 m"),
    "tidy_no_meshes": n_("Select the meshes to tidy"),
    "edit_set_not_restorable": n_("Show all objects in the current edit set, then try again"),
    "tidy_edit_set": n_("{name} is outside the current mesh edit set"),
    "tidy_shared_mesh": n_("{name} shares its mesh. Make it single-user before using Tidy Mesh"),
    "tidy_index_binding": n_("{dependent} depends on the topology of {name}. Tidy Mesh left it intact"),
    "tidy_mode": n_("Tidy Mesh could not switch modes and restore the current edit set"),
    "tidy_restore_failed": n_("Tidy Mesh could not restore {names} after the write failed"),
    "tidy_custom_normals": n_("{name} has custom split normals. Turn on Clear Custom Normals to clean it anyway"),
    "tidy_attribute": n_("Tidy Mesh left {name} intact because it cannot check the {attribute} attribute"),
    "save_version_unsaved": n_("Save the file first. Save Version keeps copies beside it"),
    "save_version_confirm": n_("Answer Angelo's question about saving; the numbered copy follows the save"),
    "save_version_color_config": n_("The project's color configuration failed to load. Restore it and restart Angelo "
                                    "to use Save Version; File > Save still saves the file"),
    "save_version_folder": n_("The versions folder must be a real directory beside the working file"),
    "save_version_failed": n_("Could not save {name}"),
    "save_version_relative_path": n_("Could not preserve path {path} in the version"),
    "save_version_linked_bake": n_("The linked bake on {name} uses the working file in {path}. Its path would change in the version"),
    "save_version_io": n_("Could not keep a numbered copy. {detail}"),
    "collect_no_objects": n_("Select the objects to collect"),
    "collect_imported": n_("{name} belongs to a collection importer"),
    "collect_shared": n_("{name} is also used by another scene. Its memberships would change there too"),
    "collect_dependency": n_("{name} supplies collection data to {dependent}. Its memberships would change there too"),
    "solo_no_collection": n_("Make an object in a visible collection active to solo it"),
    "helper_context": n_("This command is unavailable in the current context"),
    "helper_failed": n_("Quick Helpers could not finish. {detail}"),
}


def refusal_text(error, *, report=False):
    key = str(error)
    template = REFUSALS.get(key)
    fields = error.fields
    if template is None:
        template, fields = REFUSALS["helper_failed"], {"detail": key}
    return (rpt_ if report else iface_)(template, **fields)


def tidy_summary(tidied):
    """Build the artist-facing Tidy Mesh status-bar report, including cleared custom normals."""
    removed = sum(mesh["before"]["points"] - mesh["after"]["points"] for mesh in tidied)
    faces = sum(mesh["before"]["faces"] - mesh["after"]["faces"] for mesh in tidied)
    cleared = sum(1 for mesh in tidied if mesh.get("custom_normals_cleared"))
    meshes_txt = plural_(len(tidied), "{count} mesh", "{count} meshes")
    if cleared:
        return iface_("Tidied {meshes}: {points} points and {faces} faces fewer; cleared custom normals on {cleared}",
                      meshes=meshes_txt, points=removed, faces=faces,
                      cleared=plural_(cleared, "{count} mesh", "{count} meshes"))
    return iface_("Tidied {meshes}: {points} points and {faces} faces fewer",
                  meshes=meshes_txt, points=removed, faces=faces)
