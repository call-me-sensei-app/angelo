# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Why a conversation's reference can't be read now but may be later (``references``, which names them too). Both are
ValueErrors, so a caller that only knows a reference failed handles them as it always did."""


class ReferencePending(ValueError):
    """A PDF's text is being extracted on another thread; read it again shortly."""


class ImageMissing(ValueError):
    """No image file with that reference_id in this conversation's folder, yet: unlike a malformed id or a file over
    the limit, one may still be written (a live page waits for it, ``session_page_pending``)."""


# What ``angelo_read_reference`` says of a file with no text to read (a picture, a binary 3D asset): never the
# snapshot's path, which is in the private state folder no agent script may open (attachment_file).
NO_TEXT_NOTE = ("No text to read: a picture reaches you with the message it came with, and a 3D asset is attached, "
                "not imported. To use the file in the scene, angelo_attachment_file {reference} brings it in: a "
                "picture as image, a model as objects.")
