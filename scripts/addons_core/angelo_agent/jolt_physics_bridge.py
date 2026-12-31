# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""High-level RAII session wrapper around Angelo's native multi-threaded Jolt 5.6.0 engine (NO_NUMPY_OK)."""

import ctypes as C

from .jolt_physics_cache import write_blender_rigidbody_bphys_cache  # noqa: F401  Re-exported.
from .jolt_physics_ctypes import (  # noqa: F401  Re-exported.
    ABI_VERSION,
    CON_FIXED,
    CON_GENERIC,
    CON_GENERIC_SPRING,
    CON_HINGE,
    CON_MOTOR,
    CON_PISTON,
    CON_POINT,
    CON_SLIDER,
    DOF_ALL,
    DOF_RX,
    DOF_RY,
    DOF_RZ,
    DOF_TX,
    DOF_TY,
    DOF_TZ,
    JoltBackendInfoC,
    JoltBodyDescC,
    JoltConstraintDescC,
    JoltPhysicsError,
    JoltProgressFn,
    JoltStepStatsC,
    JoltWorldDescC,
    LIMIT_FREE,
    LIMIT_LIMITED,
    LIMIT_LOCKED,
    MOTION_DYNAMIC,
    MOTION_KINEMATIC,
    MOTION_STATIC,
    _c_f32_p,
    _c_f64_p,
    _c_i32_p,
    _c_i8_p,
    find_jolt_library,
    jolt_backend_info,
    jolt_backend_public_info,
    load_jolt_library,
)


class JoltWorldSession:
    """RAII wrapper around a native multi-threaded ``AngeloJoltWorld`` session."""

    def __init__(
        self,
        *,
        gravity=(0.0, 0.0, -9.80665),
        max_bodies=16384,
        max_body_pairs=None,
        max_contact_constraints=None,
        num_velocity_steps=10,
        num_position_steps=2,
        num_threads=0,
        allow_sleeping=True,
        baumgarte=0.2,
        sleep_velocity_threshold=0.0,
    ):
        self._lib = load_jolt_library()
        if self._lib is None:
            info = jolt_backend_public_info()
            raise JoltPhysicsError(f"Native Jolt library unavailable ({info.get('error') or 'not_found'})")
        desc = JoltWorldDescC()
        desc.gravity[0], desc.gravity[1], desc.gravity[2] = float(gravity[0]), float(gravity[1]), float(gravity[2])
        desc.max_bodies = int(max_bodies)
        desc.max_body_pairs = int(max_body_pairs) if max_body_pairs is not None else int(max(1024, max_bodies * 8))
        desc.max_contact_constraints = (
            int(max_contact_constraints) if max_contact_constraints is not None else int(max(1024, max_bodies * 4))
        )
        desc.num_velocity_steps = int(num_velocity_steps)
        desc.num_position_steps = int(num_position_steps)
        desc.num_threads = int(num_threads)
        desc.allow_sleeping = 1 if allow_sleeping else 0
        desc.baumgarte = float(baumgarte)
        desc.speculative_contact_distance = 0.02
        desc.min_velocity_for_restitution = 1.0
        desc.sleep_velocity_threshold = float(sleep_velocity_threshold)
        self._ptr = self._lib.angelo_jolt_world_create(C.byref(desc))
        if not self._ptr:
            raise JoltPhysicsError("Failed to initialize AngeloJoltWorld")
        self.num_bodies = 0
        self.num_constraints = 0

    def __enter__(self):
        return self

    def __exit__(self, _et, _ev, _tb):
        self.close()

    def close(self):
        if getattr(self, "_ptr", None):
            self._lib.angelo_jolt_world_destroy(self._ptr)
            self._ptr = None

    def shape_box(self, hx, hy, hz, convex_radius=0.005):
        sid = int(self._lib.angelo_jolt_shape_create_box(self._ptr, float(hx), float(hy), float(hz), float(convex_radius)))
        if sid < 0:
            raise JoltPhysicsError(f"Box shape creation failed ({sid})")
        return sid

    def shape_sphere(self, radius):
        sid = int(self._lib.angelo_jolt_shape_create_sphere(self._ptr, float(radius)))
        if sid < 0:
            raise JoltPhysicsError(f"Sphere shape creation failed ({sid})")
        return sid

    def shape_capsule(self, radius, half_cylinder_height):
        sid = int(self._lib.angelo_jolt_shape_create_capsule(self._ptr, float(radius), float(half_cylinder_height)))
        if sid < 0:
            raise JoltPhysicsError(f"Capsule shape creation failed ({sid})")
        return sid

    def shape_cylinder(self, radius, half_height, convex_radius=0.005):
        sid = int(self._lib.angelo_jolt_shape_create_cylinder(self._ptr, float(radius), float(half_height), float(convex_radius)))
        if sid < 0:
            raise JoltPhysicsError(f"Cylinder shape creation failed ({sid})")
        return sid

    def shape_cone(self, radius, height, convex_radius=0.005):
        sid = int(self._lib.angelo_jolt_shape_create_cone(self._ptr, float(radius), float(height), float(convex_radius)))
        if sid < 0:
            raise JoltPhysicsError(f"Cone shape creation failed ({sid})")
        return sid

    def shape_convex_hull(self, verts_xyz, convex_radius=0.005):
        import numpy as np
        arr = np.ascontiguousarray(verts_xyz, dtype=np.float32).reshape(-1, 3)
        sid = int(self._lib.angelo_jolt_shape_create_convex_hull(
            self._ptr, arr.ctypes.data_as(_c_f32_p), int(len(arr)), float(convex_radius),
        ))
        if sid < 0:
            raise JoltPhysicsError(f"Convex hull shape creation failed ({sid})")
        return sid

    def shape_static_mesh(self, verts_xyz, tris_idx):
        import numpy as np
        v_arr = np.ascontiguousarray(verts_xyz, dtype=np.float32).reshape(-1, 3)
        t_arr = np.ascontiguousarray(tris_idx, dtype=np.int32).reshape(-1, 3)
        sid = int(self._lib.angelo_jolt_shape_create_static_mesh(
            self._ptr, v_arr.ctypes.data_as(_c_f32_p), int(len(v_arr)),
            t_arr.ctypes.data_as(_c_i32_p), int(len(t_arr)),
        ))
        if sid < 0:
            raise JoltPhysicsError(f"Static mesh shape creation failed ({sid})")
        return sid

    def shape_compound(self, sub_shape_ids, sub_pos_xyz=None, sub_rot_wxyz=None):
        import numpy as np
        ids = np.ascontiguousarray(sub_shape_ids, dtype=np.int32).reshape(-1)
        pos_p = rot_p = None
        if sub_pos_xyz is not None:
            pos_arr = np.ascontiguousarray(sub_pos_xyz, dtype=np.float32).reshape(len(ids), 3)
            pos_p = pos_arr.ctypes.data_as(_c_f32_p)
        if sub_rot_wxyz is not None:
            rot_arr = np.ascontiguousarray(sub_rot_wxyz, dtype=np.float32).reshape(len(ids), 4)
            rot_p = rot_arr.ctypes.data_as(_c_f32_p)
        sid = int(self._lib.angelo_jolt_shape_create_compound(
            self._ptr, ids.ctypes.data_as(_c_i32_p), pos_p, rot_p, int(len(ids)),
        ))
        if sid < 0:
            raise JoltPhysicsError(f"Compound shape creation failed ({sid})")
        return sid

    def shape_was_fallback(self, shape_id):
        rc = int(self._lib.angelo_jolt_shape_was_fallback(self._ptr, int(shape_id)))
        return rc > 0

    def add_body(self, desc: JoltBodyDescC):
        bid = int(self._lib.angelo_jolt_add_body(self._ptr, C.byref(desc)))
        if bid < 0:
            raise JoltPhysicsError(f"Body creation failed ({bid})")
        self.num_bodies += 1
        return bid

    def add_constraint(self, desc: JoltConstraintDescC):
        cid = int(self._lib.angelo_jolt_add_constraint(self._ptr, C.byref(desc)))
        if cid >= 0:
            self.num_constraints += 1
        return cid

    def apply_body_impulse(self, body_idx, impulse_xyz, world_point=None):
        imp = (C.c_float * 3)(float(impulse_xyz[0]), float(impulse_xyz[1]), float(impulse_xyz[2]))
        pt_p = None
        if world_point is not None:
            pt = (C.c_double * 3)(float(world_point[0]), float(world_point[1]), float(world_point[2]))
            pt_p = C.cast(pt, _c_f64_p)
        return int(self._lib.angelo_jolt_apply_body_impulse(self._ptr, int(body_idx), imp, pt_p))

    def apply_radial_impulse(self, center_xyz, radius, total_impulse_ns, upward_lift=0.0):
        ctr = (C.c_double * 3)(float(center_xyz[0]), float(center_xyz[1]), float(center_xyz[2]))
        return int(self._lib.angelo_jolt_apply_radial_impulse(
            self._ptr, ctr, float(radius), float(total_impulse_ns), float(upward_lift),
        ))

    def step_frames(
        self,
        frames,
        *,
        frame_dt=1.0 / 24.0,
        substeps_per_frame=4,
        kin_indices=None,
        kin_pos_xyz=None,
        kin_rot_wxyz=None,
        kin_active_flags=None,
        progress_cb=None,
    ):
        import numpy as np
        n_f = max(1, int(frames))
        nb = self.num_bodies
        nc = self.num_constraints
        out_pos = np.zeros((n_f, nb, 3), dtype=np.float64)
        out_rot = np.zeros((n_f, nb, 4), dtype=np.float32)
        out_brk = np.full((nc,), -1, dtype=np.int32) if nc > 0 else np.zeros((0,), dtype=np.int32)

        num_kin = 0
        ki_p = kp_p = kr_p = ka_p = None
        if kin_indices is not None and len(kin_indices) > 0:
            ki_arr = np.ascontiguousarray(kin_indices, dtype=np.int32).reshape(-1)
            kp_arr = np.ascontiguousarray(kin_pos_xyz, dtype=np.float64).reshape(n_f, len(ki_arr), 3)
            kr_arr = np.ascontiguousarray(kin_rot_wxyz, dtype=np.float32).reshape(n_f, len(ki_arr), 4)
            num_kin = int(len(ki_arr))
            ki_p = ki_arr.ctypes.data_as(_c_i32_p)
            kp_p = kp_arr.ctypes.data_as(_c_f64_p)
            kr_p = kr_arr.ctypes.data_as(_c_f32_p)
            if kin_active_flags is not None:
                ka_arr = np.ascontiguousarray(kin_active_flags, dtype=np.int8).reshape(n_f, num_kin)
                ka_p = ka_arr.ctypes.data_as(_c_i8_p)

        cb_ref = JoltProgressFn(lambda f, tot, _ud: int(bool(progress_cb(int(f), int(tot))))) if progress_cb is not None else JoltProgressFn(0)
        stats = JoltStepStatsC()
        rc = int(self._lib.angelo_jolt_step_frames(
            self._ptr, n_f, float(frame_dt), int(substeps_per_frame),
            int(nb), int(nc),
            ki_p, num_kin, kp_p, kr_p, ka_p,
            out_pos.ctypes.data_as(_c_f64_p) if nb > 0 else None,
            out_rot.ctypes.data_as(_c_f32_p) if nb > 0 else None,
            out_brk.ctypes.data_as(_c_i32_p) if nc > 0 else None,
            cb_ref, None, C.byref(stats),
        ))
        err_code = int(stats.error_code)
        if rc != 0 or err_code != 0:
            if rc == -20 or stats.cancelled:
                msg = f"Jolt simulation cancelled at frame {int(stats.frames_completed)}/{n_f}"
            elif rc == -10 or err_code > 0:
                msg = (
                    f"Jolt contact/pair capacity overflow (error_code={err_code}) at frame "
                    f"{int(stats.failed_frame)} substep {int(stats.failed_substep)} "
                    f"(max_body_pairs={int(stats.max_body_pairs)}, "
                    f"max_contact_constraints={int(stats.max_contact_constraints)})"
                )
            elif rc == -11:
                msg = f"Jolt produced non-finite body pose or velocity at frame {int(stats.failed_frame)}"
            else:
                msg = f"Jolt step_frames failed (rc={rc}, error_code={err_code})"
            raise JoltPhysicsError(
                msg,
                error_code=err_code if err_code else abs(rc),
                failed_frame=int(stats.failed_frame),
                failed_substep=int(stats.failed_substep),
                max_body_pairs=int(stats.max_body_pairs),
                max_contact_constraints=int(stats.max_contact_constraints),
                cancelled=bool(stats.cancelled or rc == -20),
            )
        return out_pos, out_rot, out_brk, {
            "frames_completed": int(stats.frames_completed),
            "total_substeps": int(stats.total_substeps),
            "active_bodies_final": int(stats.active_bodies_final),
            "sleeping_bodies_final": int(stats.sleeping_bodies_final),
            "broken_constraints_total": int(stats.broken_constraints_total),
            "broken_bonds_total": int(stats.broken_bonds_total),
            "intact_bonds_final": int(stats.intact_bonds_final),
            "first_break_frame": int(stats.first_break_frame),
            "last_break_frame": int(stats.last_break_frame),
            "settled_frame": int(stats.settled_frame),
            "contact_events_total": int(stats.contact_events_total),
            "max_linear_speed": round(float(stats.max_linear_speed), 4),
            "max_contact_impulse": round(float(stats.max_contact_impulse), 4),
            "solve_ms": round(float(stats.solve_ms), 2),
            "error_code": err_code,
            "failed_frame": int(stats.failed_frame),
            "failed_substep": int(stats.failed_substep),
            "max_body_pairs": int(stats.max_body_pairs),
            "max_contact_constraints": int(stats.max_contact_constraints),
            "cancelled": bool(stats.cancelled),
        }
