# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified OpenNURBS .3dm entry point: optional rhino3dm fast path + standards-compliant v2-v8 chunk decoder (NO_NUMPY_OK)."""

from .cad_3dm_chunks import ON_UNIT_SYSTEM_TO_M
from .cad_3dm_geometry import _parse_opennurbs_3dm_chunks


def _try_rhino3dm_fastpath(raw_bytes, scale, segs=32):
    """Use optional rhino3dm library if installed (supports Mesh, Brep, Extrusion, Curve & document units)."""
    try:
        import rhino3dm  # type: ignore
    except ImportError:
        return None
    try:
        model = rhino3dm.File3dm.FromByteArray(raw_bytes)
    except Exception:
        return None
    if model is None:
        return None

    # Honor explicit caller scale; if scale is None, read document ModelUnitSystem.
    eff_scale = float(scale) if scale is not None else 0.001
    if scale is None:
        try:
            u_val = int(model.Settings.ModelUnitSystem.value)
            eff_scale = ON_UNIT_SYSTEM_TO_M.get(u_val, 0.001)
        except Exception:
            eff_scale = 0.001

    verts, faces, edges = [], [], []
    n_curve = max(12, int(segs))
    for obj in model.Objects:
        geom = obj.Geometry
        meshes = []
        if isinstance(geom, rhino3dm.Mesh):
            meshes.append(geom)
        elif isinstance(geom, rhino3dm.Brep):
            for face in geom.Faces:
                m = face.GetMesh(rhino3dm.MeshType.Render) or face.GetMesh(rhino3dm.MeshType.Any)
                if m is not None:
                    meshes.append(m)
        elif hasattr(rhino3dm, "Extrusion") and isinstance(geom, rhino3dm.Extrusion):
            m = geom.GetMesh(rhino3dm.MeshType.Render) or geom.GetMesh(rhino3dm.MeshType.Any)
            if m is not None:
                meshes.append(m)
        elif isinstance(geom, rhino3dm.Curve):
            dom = geom.Domain
            t0, t1 = float(dom.T0), float(dom.T1)
            if t1 > t0:
                base = len(verts)
                for k in range(n_curve + 1):
                    pt = geom.PointAt(t0 + (t1 - t0) * (k / float(n_curve)))
                    verts.append((float(pt.X) * eff_scale, float(pt.Y) * eff_scale, float(pt.Z) * eff_scale))
                    if k > 0:
                        edges.append((base + k - 1, base + k))
        for m in meshes:
            base = len(verts)
            for v in m.Vertices:
                verts.append((float(v.X) * eff_scale, float(v.Y) * eff_scale, float(v.Z) * eff_scale))
            for f in m.Faces:
                a, b, c, d = int(f[0]), int(f[1]), int(f[2]), int(f[3])
                faces.append([a + base, b + base, c + base] if c == d else [a + base, b + base, c + base, d + base])
    return (verts, faces, edges) if verts else None


def parse_opennurbs_3dm(raw_bytes, scale, segs=32, _eval_curve_fn=None, _eval_surf_fn=None):
    """Parse genuine OpenNURBS .3dm v2-v8 binary files via optional rhino3dm fast path or unified native chunk decoder."""
    fast = _try_rhino3dm_fastpath(raw_bytes, scale, segs=segs)
    if fast is not None:
        return fast
    return _parse_opennurbs_3dm_chunks(raw_bytes, float(scale if scale is not None else 0.001), segs=segs)
