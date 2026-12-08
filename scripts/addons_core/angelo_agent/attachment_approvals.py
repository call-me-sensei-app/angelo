# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The approval card of ``angelo_attachment_file`` (``attachment_file``; doc/angelo/agent_chat.rst, "Using an
attachment in the scene"), shown in Ask. ``approvals.approval_message`` routes the tool here with the file's label
(``attachment_file.card_target`` for a direct reference, or the folder's label and full relative path from
``pending_delivery``); text is translated where it is drawn (whole sentences)."""

from pathlib import PurePosixPath

from .ui_text import filename_title, iface_, n_

LABELLED = True   # approvals.approval_message passes target_labels: {"file": label}.
TITLE = n_("Bring in an attached file")
TITLE_NAMED = n_("Bring “{name}” into the scene")
BODY = n_("Angelo brings it in itself: a picture is added to this file as a packed image, a model goes into a new "
          "collection. New imports and repairs can be undone in one step.")   # Unknown suffix.
BODY_PICTURE = n_("Angelo packs the picture in this Blender file. A new image or a repair takes one Undo step. "
                  "Reusing an unchanged image adds no step.")
BODY_MODEL = n_("Angelo imports the model into a new collection. Undo removes it in one step.")
WARNING = n_("Angelo reads only this file. Nothing in it runs.")


def _body(label):
    """The card's sentence for what the label names: a picture, a model, or either (attachment_folder.SCENE_SUFFIXES;
    a folder file's label ends in its path)."""
    from .attachment_folder import PICTURES, SCENE_SUFFIXES
    suffix = PurePosixPath(label.replace("\\", "/")).suffix.lower()
    if suffix in PICTURES:
        return BODY_PICTURE
    return BODY_MODEL if suffix in SCENE_SUFFIXES else BODY


def message(name, args, usage_label="", target_labels=None):
    label = str((target_labels or {}).get("file") or "")
    title = filename_title(TITLE_NAMED, label, path="path" in args) if label else iface_(TITLE)
    source = args.get("path", label) if label else ""
    return {"title": title, "body": iface_(_body(source)), "warning": iface_(WARNING)}


def picture_path(controller, arguments):
    """The existing picture snapshot that the card previews, if this is a direct picture attachment."""
    from . import attachment_file
    from .attachment_folder import PICTURES
    reference = arguments.get("reference")
    record = attachment_file.attached(controller, reference) if reference else None
    if record and PurePosixPath(str(record.get("name") or "")).suffix.lower() in PICTURES:
        return record.get("path")
    return None
