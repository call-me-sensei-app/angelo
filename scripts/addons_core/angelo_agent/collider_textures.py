# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a Flesh collider's textures are now: one state for the body's revision and the commit fence.

A collider's Displace, Wave or Warp modifier samples a texture. The stage evaluates a private copy of the
texture, so an edit to the texture (a Clouds noise scale, an image painted over) between preview and commit
changes the contact surface without changing the collider. Its state is therefore part of both the observed
revision (``scene_metadata.modifiers`` with ``textures``) and the Flesh commit fence (``program_flesh._geometry``):
every RNA setting of the texture (its colour ramp and noise settings included, ``program_dependencies._rna_values``)
and, for an image texture, the image's decode settings and the pixels Blender samples: the buffer it holds, or what a
sample would decode when it holds none (``_sampled``). A reload or repaint that changes the sampled pixels is a new
state, a cache fill or eviction is not (tk-flesh4 MUST 1, tk-flesh6 MUST 1, tk-flesh8 MUST 3).
"""

from .refusal_codes import refusal_code


def modifier_textures(modifier):
    """The textures ``modifier`` samples (its texture pointers, from RNA)."""
    from .generic_settings import foreign_ids
    found = []
    for field in foreign_ids(modifier):
        value = getattr(modifier, field)
        if "Texture" in getattr(getattr(value, "bl_rna", None), "identifier", ""):
            found.append(value)
    return found


def texture_state(texture, scene, budget):
    """A hashable state of ``texture`` as Blender samples it in ``scene`` now, charged to ``budget`` ([items, packed
    bytes]); raises ``ProgramError`` past it."""
    from .program_dependencies import _rna_values
    state = [texture.bl_rna.identifier, texture.session_uid, _rna_values(texture, budget=budget)]
    image = getattr(texture, "image", None)
    if image is not None:
        from .export_baked_images import _settings
        user = getattr(texture, "image_user", None)
        frame = scene.frame_current
        state += [image.session_uid, repr(_settings(image)), repr(_settings(user)) if user is not None else None,
                  _sampled(image, user, frame, scene.render, budget)]
    return state


def _sampled(image, user, frame, render, budget):
    """The pixels Blender samples from ``image``: the buffer it holds, or, holding none, what a sample would decode
    from its source (``export_baked_images._held``: the same native read either way), so a cache fill or eviction
    leaves it equal (review tk-flesh8 MUST 3) and a reload or repaint that changes pixels changes it (tk-flesh6
    MUST 1). Natively, every selected tile is metered before decoding or hashing without retaining cold tiles or
    auto-packing the live Image (review tk-flesh9 MUST 1)."""
    import hashlib
    from . import export_baked_images as images
    from .program_jobs import ProgramError
    if budget[1] < 0:
        raise ProgramError("A Flesh collider's texture image exceeds the bounded read budget", code="LIMIT_EXCEEDED")
    hasher = hashlib.blake2b(digest_size=16)
    if getattr(images.NATIVE, "pixels", None) is not None:
        try:
            charged = images._held(image, user, frame, hasher, render, max_bytes=budget[1])
        except OverflowError as error:
            raise ProgramError("A Flesh collider's texture image exceeds the bounded read budget",
                               code="LIMIT_EXCEEDED") from error
        budget[1] -= charged
        if budget[1] < 0:
            raise ProgramError("A Flesh collider's texture image exceeds the bounded read budget", code="LIMIT_EXCEEDED")
        return hasher.hexdigest()
    # Non-native stand-in path (host tests without _bpy._angelo_digest): meter each tile before continuing.
    tiles = list(image.tiles) if image.source == "TILED" else [None]
    for tile in tiles:
        width, height = tuple(tile.size) if tile is not None else tuple(image.size)
        is_float = getattr(tile, "is_float", image.is_float) if tile is not None else image.is_float
        channels = getattr(tile, "channels", image.channels) if tile is not None else image.channels
        budget[1] -= width * height * (channels if is_float else 4) * (4 if is_float else 1)
        if budget[1] < 0:
            raise ProgramError("A Flesh collider's texture image exceeds the bounded read budget", code="LIMIT_EXCEEDED")
    try:
        images._held(image, user, frame, hasher, render)
    except OverflowError as error:
        raise ProgramError("A Flesh collider's texture image exceeds the bounded read budget",
                           code="LIMIT_EXCEEDED") from error
    return hasher.hexdigest()


def textures_state(objects, scene, budget):
    """Each texture the ``objects``' modifiers sample, once, in a stable order."""
    seen, states = set(), []
    for obj in objects:
        for modifier in obj.modifiers:
            for texture in modifier_textures(modifier):
                if texture.session_uid not in seen:
                    seen.add(texture.session_uid)
                    states.append(texture_state(texture, scene, budget))
    return tuple(sorted(states, key=lambda state: state[1]))


def revision_state(texture, scene, work):
    """``texture_state`` charged to an observation ``work`` budget (``BudgetExceeded`` past it), read once per pass
    for a texture several modifiers share."""
    from .program_dependencies import fingerprint_budget
    from .program_jobs import ProgramError
    from .scene_read_values import BudgetExceeded
    shared = getattr(work, "shared", None)
    key = ("collider_texture", texture.session_uid)
    if shared is not None and key in shared:
        return shared[key]
    budget = [fingerprint_budget()[0], min(fingerprint_budget()[1], getattr(work, "packed", 0) or 0)]
    start = list(budget)
    try:
        state = texture_state(texture, scene, budget)
    except ProgramError as error:   # The fingerprint walk's limit is this pass's budget being exhausted.
        if refusal_code(error) == "LIMIT_EXCEEDED":
            raise BudgetExceeded() from error
        raise
    work.take(items=start[0] - budget[0], packed=start[1] - budget[1])
    if shared is not None:
        shared[key] = state
    return state
