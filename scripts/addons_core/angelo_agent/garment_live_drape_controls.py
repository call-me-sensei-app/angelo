# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live pose-coupled collider refresh, wind, macro stiffness/creases, unbuttoning & fold snapshots for LiveDrapeSession.

Kept separate from ``garment_live_drape_sim.py`` so every module stays strictly under the 500-line ceiling.
"""

import numpy as np

from .deformable_solver_colliders import _extract_evaluated_colliders, _make_evaluated_collider_query
from .ref_mannequin_math import compute_active_button_pairs, map_fabric_macros, wind_vector_for_dir


def refresh_live_colliders(session, depsgraph=None):
    """Re-extract evaluated collider surfaces (e.g. after live armature posing) and push to GPU/CPU solver."""
    surfaces = ([session.body] if session.body is not None else []) + list(getattr(session, "obstacles", ()) or ())
    if not surfaces:
        return False
    cv, ct = _extract_evaluated_colliders(surfaces, depsgraph)
    if cv is None or ct is None or not len(cv):
        return False
    session.body_query = _make_evaluated_collider_query(cv, ct)
    if session._gpu_sim is not None:
        session._gpu_sim.set_collider_mesh(cv, ct)
    return True


def set_live_wind(session, wind_speed=0.0, wind_dir="FRONT"):
    """Update live wind vector on both native GPU/C++ and NumPy XPBD paths."""
    vec = wind_vector_for_dir(wind_dir, wind_speed)
    session.wind_vec = np.asarray(vec, dtype=np.float64)
    session.wind_speed = max(0.0, min(1.0, float(wind_speed)))
    session.wind_dir = str(wind_dir or "FRONT").upper()
    if session._gpu_sim is not None:
        session._gpu_sim.wind_vec = session.wind_vec.copy()
    return vec


def set_live_macro_fabric(session, stiffness=0.5, creases=0.5):
    """Apply plain-English Stiffness (Soft..Crisp) and Creases (Round..Sharp) sliders live."""
    m = map_fabric_macros(stiffness, creases)
    session.macro_stiffness = max(0.0, min(1.0, float(stiffness)))
    session.macro_creases = max(0.0, min(1.0, float(creases)))
    session.macro_stretch_mult = m["stretch_mult"]
    session.macro_bend_mult = m["bend_mult"]
    session.macro_damping = m["damping"]
    if session._gpu_sim is not None:
        session._gpu_sim.air_damping = m["damping"]
        session._gpu_sim.bend_nonlinear = m["bend_nonlinear"]
        if session._gpu_sim.native is not None:
            session._gpu_sim.native.set_cloth_aniso(bend_nonlinear=m["bend_nonlinear"])
    return m


def set_live_unbutton_count(session, unbutton_top=0):
    """Toggle top-to-bottom placket button pairs open/closed during live cloth simulation."""
    all_pairs = list(getattr(session, "_all_button_pairs", session.button_pairs) or ())
    session._all_button_pairs = all_pairs
    active = compute_active_button_pairs(all_pairs, unbutton_top=unbutton_top)
    session.button_pairs = active
    session.unbutton_top = max(0, int(unbutton_top))
    if session._gpu_sim is not None and len(session._gpu_sim.stitches):
        n_st = len(session._gpu_sim.stitches)
        scales = np.ones(n_st, dtype=np.float64)
        # Button pairs sit at the front of loose_stitch_edges; zero out unbuttoned pairs cleanly.
        n_btn = min(len(all_pairs), n_st)
        n_open = min(session.unbutton_top, n_btn)
        if n_open > 0:
            scales[:n_open] = 0.0
        session._gpu_sim.set_cloth_aniso(stitch_scale=scales)
    return len(active)


def redrape_session(session):
    """Reset cloth vertices to pre-drape initial positions with zero velocity for a clean redrape."""
    session.pos[:] = session.initial_pos
    session.prev_pos[:] = session.initial_pos
    session.vel[:] = 0.0
    session._native_dirty = True
    if session._gpu_sim is not None:
        session._gpu_sim.pos[:] = session.initial_pos
        session._gpu_sim.vel[:] = 0.0
        if session._gpu_sim.native is not None:
            session._gpu_sim.native.set_positions(session.pos, session.vel)
            session._gpu_sim._last_native_pos = session.pos.copy()


def save_fold_shape_key(garment_obj, name="Fold_01", world_pos=None):
    """Save current (or supplied) garment vertex positions as a named non-destructive Shape Key."""
    mesh = garment_obj.data
    if mesh.shape_keys is None:
        garment_obj.shape_key_add(name="Basis", from_mix=False)
    clean = str(name or "Fold_01").strip()[:48] or "Fold_01"
    kb = mesh.shape_keys.key_blocks.get(clean)
    if kb is None:
        kb = garment_obj.shape_key_add(name=clean, from_mix=False)
    if world_pos is not None:
        mw_inv = np.asarray(garment_obj.matrix_world.inverted(), dtype=np.float64)
        local = (np.asarray(world_pos, dtype=np.float64) @ mw_inv[:3, :3].T + mw_inv[:3, 3]).astype(np.float32).ravel()
        kb.data.foreach_set("co", local)
    else:
        raw = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", raw)
        kb.data.foreach_set("co", raw)
    kb.value = 0.0
    mesh.update()
    return kb.name


def load_fold_shape_key(garment_obj, name):
    """Restore a saved named fold Shape Key into the garment mesh (and return world positions)."""
    mesh = garment_obj.data
    sks = mesh.shape_keys
    if sks is None:
        raise ValueError("Garment has no saved fold snapshots")
    kb = sks.key_blocks.get(str(name or ""))
    if kb is None:
        raise ValueError(f"Fold snapshot {name!r} not found")
    raw = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    kb.data.foreach_get("co", raw)
    mesh.vertices.foreach_set("co", raw)
    if len(sks.key_blocks) > 0:
        sks.key_blocks[0].data.foreach_set("co", raw)
    mesh.update()
    mw = np.asarray(garment_obj.matrix_world, dtype=np.float64)
    return raw.reshape(-1, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]


def list_fold_shape_keys(garment_obj):
    """List saved non-Basis fold Shape Key names on ``garment_obj``."""
    sks = getattr(getattr(garment_obj, "data", None), "shape_keys", None)
    if sks is None:
        return ()
    return tuple(kb.name for kb in sks.key_blocks[1:])
