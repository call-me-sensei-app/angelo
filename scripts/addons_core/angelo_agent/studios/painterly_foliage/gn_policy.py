# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Geometry Nodes security policy helper for ``painterly_foliage`` (NO_NUMPY_OK)."""

from ...refusal_codes import RefusalError


def is_denied_painterly_object_info(node, tree, ok_gi, sock_name, ptr_fn):
    """Allow at most one ``GeometryNodeObjectInfo`` wired from ``View Camera`` using ONLY ``Location``."""
    if not (ok_gi and sock_name == "View Camera"):
        return True
    links = getattr(tree, "links", ()) or ()
    for sock in getattr(node, "outputs", ()) or ():
        if getattr(sock, "name", "") == "Location":
            continue
        if getattr(sock, "is_linked", False):
            return True
        sp = ptr_fn(sock)
        if any(ptr_fn(getattr(lk, "from_socket", None)) == sp for lk in links):
            return True
    return False


def verify_painterly_camera_socket(tree, modifier, iface_sockets_fn, sock_id_fn, is_attr_fn, read_val_fn):
    """Verify ``View Camera`` socket is non-attribute-driven and bound only to None or a CAMERA object."""
    for item in iface_sockets_fn(tree):
        if getattr(item, "in_out", "") == "INPUT" and getattr(item, "name", "") == "View Camera":
            sid = sock_id_fn(item)
            if is_attr_fn(modifier, sid):
                raise RefusalError("View Camera socket cannot be attribute-driven", code="UNSUPPORTED")
            cam_v = read_val_fn(modifier, sid, getattr(item, "default_value", None))
            if cam_v is not None and getattr(cam_v, "type", None) != "CAMERA":
                raise RefusalError("View Camera must be a CAMERA object", code="UNSUPPORTED")
