## sl3_solve.py
#
# SPDX-License-Identifier: GPL-3.0-or-later
# (c) Momentum Creative Technology Inc. <dev@momentumcreativetech.ca>
#
# This file is part of SightLine³, a Blender add-on licensed under the
# GNU General Public License v3.0 or later (GPL-3.0-or-later).
# See the LICENSE file or https://momentumcreativetech.ca/licenses-legal for details.


from __future__ import annotations

import bpy
from math import atan2, pi, sqrt, radians
from mathutils import Vector, Matrix, Quaternion
from .sl3_state import ensure_default_outer_z, sl3_internal_edit_scope, sl3_get_lens_preset, sl3_lens_preset_is_outlier


# -----------------------------
# Small helpers
# -----------------------------

def _wrap_pi(a: float) -> float:
    """Wrap angle to [-pi, pi]."""
    while a > pi:
        a -= 2.0 * pi
    while a < -pi:
        a += 2.0 * pi
    return a


def _clamp(x: float, a: float, b: float) -> float:
    return a if x < a else b if x > b else x


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    """
    Smoothstep in [0,1]. Returns 0 at <=edge0 and 1 at >=edge1.
    """
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = _clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _screen_dir_from_uv(p0_uv: Vector, p1_uv: Vector) -> Vector | None:
    """
    Screen-space direction in UV coordinates from p0 -> p1.
    Direction only; UV space is fine for angular alignment.
    """
    d = Vector((p1_uv.x - p0_uv.x, p1_uv.y - p0_uv.y))
    if d.length < 1e-8:
        return None
    d.normalize()
    return d


def _project_dir_cam_to_screen(v_cam: Vector) -> Vector | None:
    """
    Project a direction in CAMERA space into screen-plane direction.
    Camera looks along local -Z. Points in front have negative z.
    For a direction, use (x/-z, y/-z).
    """
    denom = -float(v_cam.z)
    if abs(denom) < 1e-8:
        return None
    p = Vector((float(v_cam.x) / denom, float(v_cam.y) / denom))
    if p.length < 1e-8:
        return None
    p.normalize()
    return p


def _line_intersection_2d(p1: Vector, p2: Vector, p3: Vector, p4: Vector) -> Vector | None:
    """
    2D infinite line intersection in UV-space.
    Returns None if parallel / nearly parallel.
    """
    x1, y1 = float(p1.x), float(p1.y)
    x2, y2 = float(p2.x), float(p2.y)
    x3, y3 = float(p3.x), float(p3.y)
    x4, y4 = float(p4.x), float(p4.y)
    den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(den) < 1e-12:
        return None
    px = ((x1 * y2 - y1 * x2) * (x3 - x4) - (x1 - x2) * (x3 * y4 - y3 * x4)) / den
    py = ((x1 * y2 - y1 * x2) * (y3 - y4) - (y1 - y2) * (x3 * y4 - y3 * x4)) / den
    return Vector((px, py))


def _compute_vpz_measured_uv(s_cam) -> Vector | None:
    """Compute VPz from three image-space Z lines (if available).

    Lines (image-space):
      L1: ZBOT -> ZTOP (center post)
      L2: Z2BOT -> Y2    (Y fan-top, shared top for Z2)
      L3: Z3BOT -> X2    (X fan-top, shared top for Z3)

    Note:
      - For historical compatibility, the property name for the Z3 bottom handle
        may still be stored as `z3_top_uv` in state (it is treated as Z3 bottom).

    Returns a robust VPz estimate as the median of pairwise intersections.
    """
    try:
        if not bool(getattr(s_cam, "outer_z_enabled", False)):
            return None
        if (not bool(getattr(s_cam, "has_camera_match", False))) and (not bool(getattr(s_cam, "outer_z_use_in_solve_override", False))):
            return None

        # Pull UVs
        zb = Vector(s_cam.z_bottom_uv)
        zt = Vector(s_cam.z_top_uv)

        # Outer-Z UVs may be absent in older state files; guard.
        if not (hasattr(s_cam, 'z2_bottom_uv') and hasattr(s_cam, 'z3_top_uv')):
            return None

        z2b = Vector(getattr(s_cam, 'z2_bottom_uv'))
        y2  = Vector(getattr(s_cam, 'y2_end_uv'))   # shared top for Z2 (fan-top)

        # Z3 is now anchored to the fan TOP (X2). The Z3 movable handle is the bottom.
        # Keep backward compatibility: use x2_end_uv if present, otherwise fall back to x_end_uv.
        x2  = Vector(getattr(s_cam, 'x2_end_uv', getattr(s_cam, 'x_end_uv')))
        z3b = Vector(getattr(s_cam, 'z3_top_uv'))   # stored name; semantically Z3 bottom

        # Intersections (pairwise)
        i12 = _line_intersection_2d(zb, zt, z2b, y2)
        i13 = _line_intersection_2d(zb, zt, z3b, x2)
        i23 = _line_intersection_2d(z2b, y2, z3b, x2)

        pts = [p for p in (i12, i13, i23) if p is not None]
        if not pts:
            return None

        # Robust combine: median in u and v
        us = sorted(float(p.x) for p in pts)
        vs = sorted(float(p.y) for p in pts)
        mid = len(pts) // 2
        if len(pts) % 2 == 1:
            return Vector((us[mid], vs[mid]))
        else:
            return Vector(((us[mid - 1] + us[mid]) * 0.5, (vs[mid - 1] + vs[mid]) * 0.5))
    except Exception:
        return None

def _signed_distance_point_to_line_2d(p: Vector, a: Vector, b: Vector) -> tuple[float, Vector, Vector] | None:
    """
    Signed distance from point p to infinite line through a->b in 2D.
    Returns (signed_dist, proj_point, unit_normal) or None if degenerate.
    """
    ab = Vector((float(b.x - a.x), float(b.y - a.y)))
    if ab.length < 1e-12:
        return None
    ab_n = ab.normalized()

    # 2D left normal (perp)
    n = Vector((-ab_n.y, ab_n.x))
    ap = Vector((float(p.x - a.x), float(p.y - a.y)))
    signed_dist = float(ap.dot(n))

    # projection of p onto line
    t = float(ap.dot(ab_n))
    proj = Vector((float(a.x + ab_n.x * t), float(a.y + ab_n.y * t)))

    return signed_dist, proj, n


def _stabilize_principal_point_near_horizon(pp_uv: Vector, vp_x_uv: Vector, vp_y_uv: Vector,
                                            min_dist: float, max_dist: float) -> tuple[Vector, float]:
    """
    When PP approaches the horizon line (line through VPx & VPy), the solve becomes ill-conditioned.
    Softly enforce a minimum distance from that horizon and return:
      (pp_effective, horizon_weight)
    """
    res = _signed_distance_point_to_line_2d(pp_uv, vp_x_uv, vp_y_uv)
    if res is None:
        return pp_uv.copy(), 1.0

    signed_dist, proj, n = res
    d = abs(signed_dist)

    w = _smoothstep(min_dist, max_dist, d)

    side = 1.0 if signed_dist >= 0.0 else -1.0
    pp_safe = proj + (n * (side * float(min_dist)))

    pp_eff = (pp_safe * (1.0 - w)) + (pp_uv * w)
    return pp_eff, w


# -----------------------------
# Fine Tune (Camera) trims
# -----------------------------

def sl3_foc_solve_once(context, cam_obj, s_cam, settings) -> bool:
    """
    Recompute focal length once (mm) from VPx/VPy + PP.
    Safe to call on mouse-up while still in live mode.
    Returns True if lens was updated.
    """
    if cam_obj is None or s_cam is None or context is None:
        return False
    if not bool(getattr(s_cam, "has_anchor", False)):
        return False

    cam_data = getattr(cam_obj, "data", None)
    if cam_data is None:
        return False

    # Gather UVs
    zb_uv = Vector(s_cam.z_bottom_uv)
    zt_uv = Vector(s_cam.z_top_uv)
    x1_uv = Vector(s_cam.x_end_uv)
    x2_uv = Vector(s_cam.x2_end_uv)
    y1_uv = Vector(s_cam.y_end_uv)
    y2_uv = Vector(s_cam.y2_end_uv)
    pp_uv = Vector(getattr(s_cam, 'pp_solve_uv', s_cam.principal_uv) if getattr(s_cam, 'pp_solve_lock', True) else s_cam.principal_uv)

    vp_x_uv = _line_intersection_2d(zb_uv, x1_uv, zt_uv, x2_uv)
    vp_y_uv = _line_intersection_2d(zb_uv, y1_uv, zt_uv, y2_uv)
    if vp_x_uv is None or vp_y_uv is None:
        return False

    # Respect near-horizon HOLD contract (don’t “jenga” intrinsics there)
    pp_eff_uv = pp_uv
    horizon_w = 1.0
    try:
        min_d = float(getattr(settings, "pp_horizon_min_dist", 0.015))
        max_d = float(getattr(settings, "pp_horizon_max_dist", 0.080))
    except Exception:
        min_d, max_d = 0.015, 0.080

    pp_eff_uv, horizon_w = _stabilize_principal_point_near_horizon(pp_uv, vp_x_uv, vp_y_uv, min_d, max_d)

    try:
        HOLD_W = float(getattr(settings, "pp_horizon_hold_w", 0.15))
    except Exception:
        HOLD_W = 0.15

    if float(horizon_w) < float(HOLD_W):
        return False

    f_new = _solve_focal_length_mm_from_vps(vp_x_uv, vp_y_uv, pp_eff_uv, cam_data, context.scene)
    if f_new is None:
        return False

    # Record the computed focal for diagnostics (even if we reject it)
    try:
        s_cam.lens_preset_last_solved_mm = float(f_new)
    except Exception:
        pass

    # Manual focal in Refinement remains authoritative: if auto focal is off, do not apply
    if not bool(getattr(s_cam, "foc_auto", True)):
        return False

    # Lens Preset Mapping guardrail (soft bounds; never hard-lock focal length)
    try:
        mapping_key = getattr(s_cam, "lens_preset_mapping", "UNKNOWN")
        if sl3_lens_preset_is_outlier(mapping_key, float(f_new)):
            p = sl3_get_lens_preset(mapping_key)
            try:
                s_cam.lens_preset_outlier = True
                s_cam.lens_preset_outlier_message = (
                    f"Solved focal {float(f_new):.0f}mm outside preset soft range "
                    f"({float(p.get('soft_min', 0.0)):.0f}–{float(p.get('soft_max', 0.0)):.0f}mm). "
                    "Check constraints (or choose Default (Auto))."
                )
            except Exception:
                pass
            return False
        else:
            try:
                s_cam.lens_preset_outlier = False
                s_cam.lens_preset_outlier_message = ""
            except Exception:
                pass
    except Exception:
        pass

    try:
        # Apply optional auto-focal trim (micro-adjust) if present
        trim = 0.0
        try:
            trim = float(getattr(s_cam, 'foc_trim_mm', 0.0))
        except Exception:
            trim = 0.0
        cam_data.lens = float(f_new + trim)
    except Exception:
        return False

    return True


def _render_aspect(scene) -> float:
    """Render aspect ratio including pixel aspect."""
    try:
        r = scene.render
        ax = float(getattr(r, "resolution_x", 1920))
        ay = float(getattr(r, "resolution_y", 1080))
        pax = float(getattr(r, "pixel_aspect_x", 1.0))
        pay = float(getattr(r, "pixel_aspect_y", 1.0))
        denom = ay * pay
        if denom <= 1e-12:
            return 1.0
        return (ax * pax) / denom
    except Exception:
        return 1.0


def _effective_sensor_size_mm(scene, cam_data) -> tuple[float, float]:
    """
    Blender camera has sensor_width/sensor_height and sensor_fit.
    We compute an effective (sw, sh) consistent with the render aspect so that
    x/y scaling matches what users see.
    """
    sw = float(getattr(cam_data, "sensor_width", 36.0))
    sh = float(getattr(cam_data, "sensor_height", 24.0))
    aspect = _render_aspect(scene)

    fit = getattr(cam_data, "sensor_fit", 'AUTO')
    if fit == 'AUTO':
        fit = 'HORIZONTAL' if aspect >= 1.0 else 'VERTICAL'

    if fit == 'HORIZONTAL':
        # width fixed, height derived to match aspect
        sh_eff = sw / max(1e-12, aspect)
        return sw, sh_eff
    if fit == 'VERTICAL':
        # height fixed, width derived to match aspect
        sw_eff = sh * max(1e-12, aspect)
        return sw_eff, sh

    # Fallback
    return sw, sh


def _uv_delta_to_cam_ray_dir_mm(delta_uv: Vector, cam_data, scene) -> Vector | None:
    """
    Convert a UV delta (vp - pp) into a camera-space direction using real intrinsics:
      r ∝ (dx_mm, dy_mm, -f_mm)
    """
    try:
        f_mm = float(getattr(cam_data, "lens", 50.0))
    except Exception:
        f_mm = 50.0
    if f_mm < 1e-6:
        f_mm = 1e-6

    sw_mm, sh_mm = _effective_sensor_size_mm(scene, cam_data)

    dx_mm = float(delta_uv.x) * sw_mm
    dy_mm = float(delta_uv.y) * sh_mm

    v = Vector((dx_mm, dy_mm, -f_mm))
    if v.length < 1e-10:
        return None
    v.normalize()
    return v


def _cam_dir_to_uv_infty(d_cam: Vector, pp_uv: Vector, cam_data, scene) -> Vector | None:
    """Project a camera-space direction to a UV point at infinity.

    For a direction d_cam = (x,y,z) in camera space, the vanishing point in the image is:
        dx_mm = (x / -z) * f_mm
        dy_mm = (y / -z) * f_mm
        uv = pp + (dx_mm / sensor_w_mm, dy_mm / sensor_h_mm)

    Returns UV (can be outside 0..1).
    """
    try:
        if d_cam.length < 1e-12:
            return None
        if abs(float(d_cam.z)) < 1e-12:
            return None
        f_mm = float(getattr(cam_data, "lens", 50.0))
        if f_mm < 1e-6:
            f_mm = 1e-6

        sw_mm, sh_mm = _effective_sensor_size_mm(scene, cam_data)

        dx_mm = (float(d_cam.x) / -float(d_cam.z)) * f_mm
        dy_mm = (float(d_cam.y) / -float(d_cam.z)) * f_mm

        du = dx_mm / sw_mm
        dv = dy_mm / sh_mm

        return Vector((float(pp_uv.x) + du, float(pp_uv.y) + dv))
    except Exception:
        return None

def _uv_to_cam_ray_dir_intrinsics(vp_uv: Vector, pp_uv: Vector, cam_data, scene) -> Vector | None:
    """
    Intrinsics-correct VP direction:
      delta_uv = vp - pp
      ray_cam ∝ (delta_uv.x * sensor_w, delta_uv.y * sensor_h, -lens)
    """
    delta = Vector((float(vp_uv.x - pp_uv.x), float(vp_uv.y - pp_uv.y)))
    return _uv_delta_to_cam_ray_dir_mm(delta, cam_data, scene)


def _anchor_uv_to_cam_ray_dir_intrinsics(anchor_uv: Vector, pp_uv: Vector, cam_data, scene) -> Vector | None:
    """Intrinsics-correct anchor ray direction."""
    delta = Vector((float(anchor_uv.x - pp_uv.x), float(anchor_uv.y - pp_uv.y)))
    return _uv_delta_to_cam_ray_dir_mm(delta, cam_data, scene)


def _solve_focal_length_mm_from_vps(vp_x_uv: Vector, vp_y_uv: Vector, pp_uv: Vector, cam_data, scene) -> float | None:
    """
    Solve focal length (mm) from VPx/VPy + PP using orthogonality:
        (dx1*dx2 + dy1*dy2 + f^2 = 0) => f = sqrt(-(dx1*dx2 + dy1*dy2))
    where dx/dy are in sensor-mm (scaled by effective sensor size).
    Returns None if the estimate is invalid/degenerate.
    """
    sw_mm, sh_mm = _effective_sensor_size_mm(scene, cam_data)

    dx1 = float(vp_x_uv.x - pp_uv.x) * sw_mm
    dy1 = float(vp_x_uv.y - pp_uv.y) * sh_mm
    dx2 = float(vp_y_uv.x - pp_uv.x) * sw_mm
    dy2 = float(vp_y_uv.y - pp_uv.y) * sh_mm

    dot2 = (dx1 * dx2) + (dy1 * dy2)
    val = -dot2
    if not (val > 1e-9):
        return None

    f = float(sqrt(val))

    # Safety clamp; adjust later if desired.
    f = float(_clamp(f, 1.0, 5000.0))
    return f


# -----------------------------
# Basis / quaternions
# -----------------------------

def _orthonormalize_xy(x_cam: Vector, y_cam: Vector) -> tuple[Vector, Vector, Vector] | None:
    """
    Given two camera-space direction candidates (x_cam, y_cam),
    produce an orthonormal basis (x,y,z) in camera space.
    """
    if x_cam.length < 1e-10 or y_cam.length < 1e-10:
        return None

    x = x_cam.normalized()
    y = (y_cam - x * x.dot(y_cam))  # Gram-Schmidt
    if y.length < 1e-10:
        return None
    y.normalize()

    z = x.cross(y)
    if z.length < 1e-10:
        return None
    z.normalize()

    y = z.cross(x)  # recompute y for perfect orthogonality
    if y.length < 1e-10:
        return None
    y.normalize()

    return x, y, z



def _orthonormalize_xz(x_cam: Vector, z_cam: Vector, y_hint: Vector | None = None) -> tuple[Vector, Vector, Vector] | None:
    """
    Given camera-space direction candidates for X and Z (x_cam, z_cam),
    produce an orthonormal right-handed basis (x,y,z) in camera space.

    This is used when VPz is available and should be treated as a constraint:
      - z is aligned to the VPz ray direction
      - x is aligned as closely as possible to the VPx ray, while forced perpendicular to z
      - y is derived as z × x (so that x × y = z)

    If y_hint is provided, we flip (x,y) together to keep y as close as possible to y_hint.
    """
    if x_cam.length < 1e-10 or z_cam.length < 1e-10:
        return None

    z = z_cam.normalized()

    # Project x onto plane orthogonal to z
    x_proj = x_cam - z * x_cam.dot(z)
    if x_proj.length < 1e-10:
        return None
    x = x_proj.normalized()

    # Right-handed basis
    y = z.cross(x)
    if y.length < 1e-10:
        return None
    y = y.normalized()

    # Optional flip to match Y hint (keep handedness by flipping x and y together)
    if y_hint is not None and y_hint.length > 1e-10:
        if y.dot(y_hint) < 0.0:
            x = -x
            y = -y

    return x, y, z

def _slerp_quat(q_from: Quaternion, q_to: Quaternion, alpha: float) -> Quaternion:
    alpha = max(0.0, min(1.0, float(alpha)))
    try:
        return q_from.slerp(q_to, alpha)
    except Exception:
        return q_to if alpha >= 0.5 else q_from


def _quat_angle(q1: Quaternion, q2: Quaternion) -> float:
    """Unsigned angular distance between two rotations, radians."""
    try:
        dq = q1.rotation_difference(q2)
        dq.normalize()
        return float(dq.angle)
    except Exception:
        return 0.0


def _ensure_quat_continuity(q_ref: Quaternion, q: Quaternion) -> Quaternion:
    """
    Quaternions q and -q represent the same rotation, but slerp can "spin the long way"
    if we don't keep them on the same hemisphere. This prevents sudden flips.
    """
    try:
        if float(q_ref.dot(q)) < 0.0:
            return Quaternion((-q.w, -q.x, -q.y, -q.z))
    except Exception:
        pass
    return q


def _cam_up_world(Rw: Matrix) -> Vector:
    v = (Rw @ Vector((0.0, 1.0, 0.0)))  # camera +Y
    if v.length > 1e-12:
        v.normalize()
    return v


def _cam_fwd_world(Rw: Matrix) -> Vector:
    v = (Rw @ Vector((0.0, 0.0, -1.0)))  # camera -Z
    if v.length > 1e-12:
        v.normalize()
    return v


def _read_prev_desired_quat(cam_obj) -> Quaternion | None:
    """
    Read previous desired quaternion from camera ID property:
      cam_obj["sl3_prev_q_des"] = [w,x,y,z]
    """
    try:
        v = cam_obj.get("sl3_prev_q_des", None)
        if isinstance(v, (list, tuple)) and len(v) == 4:
            q = Quaternion((float(v[0]), float(v[1]), float(v[2]), float(v[3])))
            if q.magnitude > 1e-12:
                q.normalize()
                return q
    except Exception:
        pass
    return None


def _write_prev_desired_quat(cam_obj, q: Quaternion) -> None:
    """Persist previous desired quaternion on the camera as ID property."""
    try:
        qq = q.copy()
        if qq.magnitude > 1e-12:
            qq.normalize()
        cam_obj["sl3_prev_q_des"] = [float(qq.w), float(qq.x), float(qq.y), float(qq.z)]
    except Exception:
        pass


def _read_last_stable_quat(cam_obj) -> Quaternion | None:
    """
    Cached last stable desired quaternion (outside the horizon danger zone):
      cam_obj["sl3_last_stable_q_des"] = [w,x,y,z]
    """
    try:
        v = cam_obj.get("sl3_last_stable_q_des", None)
        if isinstance(v, (list, tuple)) and len(v) == 4:
            q = Quaternion((float(v[0]), float(v[1]), float(v[2]), float(v[3])))
            if q.magnitude > 1e-12:
                q.normalize()
                return q
    except Exception:
        pass
    return None


def _write_last_stable_quat(cam_obj, q: Quaternion) -> None:
    """Write cached last stable desired quaternion."""
    try:
        qq = q.copy()
        if qq.magnitude > 1e-12:
            qq.normalize()
        cam_obj["sl3_last_stable_q_des"] = [float(qq.w), float(qq.x), float(qq.y), float(qq.z)]
    except Exception:
        pass


def _up_dot_world(Rw: Matrix) -> float:
    """dot(camera_up_world, world_z). Positive means Z+ hemisphere."""
    world_z = Vector((0.0, 0.0, 1.0))
    up = _cam_up_world(Rw)
    return float(up.dot(world_z))


def _make_candidate_flip(Rw_des: Matrix) -> Matrix | None:
    """Rw_flip = Rot(pi about desired forward axis) * Rw_des"""
    fwd0 = _cam_fwd_world(Rw_des)
    if fwd0.length < 1e-12:
        return None
    rot_pi = Matrix.Rotation(pi, 3, fwd0)
    return rot_pi @ Rw_des


def _select_rotation_continuous_zplus(Rw_cur: Matrix, Rw_des: Matrix, q_prev_des: Quaternion | None, vpz_measured_uv: Vector | None, pp_eff_uv: Vector, cam_data, scene) -> Matrix:
    """
    Branch selection with a hard Z+ rule:

    - Primary rule: choose a candidate with up_dot >= 0 (Z+ hemisphere) whenever possible.
    - If both candidates are Z+ (or both not), choose by continuity.
    """
    q_cur = Rw_cur.to_quaternion()
    q_ref = q_prev_des if (q_prev_des is not None and q_prev_des.magnitude > 1e-12) else q_cur
    q_ref = q_ref.normalized() if q_ref.magnitude > 1e-12 else q_cur

    # candidate 0
    q0 = Rw_des.to_quaternion()
    up0 = _up_dot_world(Rw_des)

    # candidate 1
    Rw1 = _make_candidate_flip(Rw_des)
    if Rw1 is None:
        return Rw_des
    q1 = Rw1.to_quaternion()
    up1 = _up_dot_world(Rw1)

    ok0 = (up0 >= 0.0)
    ok1 = (up1 >= 0.0)

    # hard Z+ preference
    if ok0 and not ok1:
        return Rw_des
    if ok1 and not ok0:
        return Rw1

    # continuity tie-break
    q0c = _ensure_quat_continuity(q_ref, q0).normalized()
    q1c = _ensure_quat_continuity(q_ref, q1).normalized()
    score0 = _quat_angle(q_ref, q0c)
    score1 = _quat_angle(q_ref, q1c)
    # If we have a measured VPz, prefer the candidate whose predicted VPz is closer.
    if vpz_measured_uv is not None:
        try:
            world_z = Vector((0.0, 0.0, 1.0))
            # predicted VPz for candidate 0
            d0_cam = Rw_des.transposed() @ world_z
            vpz0 = _cam_dir_to_uv_infty(d0_cam, pp_eff_uv, cam_data, scene)
            # predicted VPz for candidate 1
            d1_cam = Rw1.transposed() @ world_z
            vpz1 = _cam_dir_to_uv_infty(d1_cam, pp_eff_uv, cam_data, scene)
            if vpz0 is not None and vpz1 is not None:
                dz0 = float((vpz0 - vpz_measured_uv).length)
                dz1 = float((vpz1 - vpz_measured_uv).length)

                # VPz promotion:
                # Treat VPz as a first-class constraint in branch selection (still secondary to Z+ and continuity,
                # but no longer a mere tie-break). Clamp to avoid extreme far-away VPz dominating the score.
                dz0 = min(dz0, 10.0)
                dz1 = min(dz1, 10.0)
                vpz_w = 1.25
                score0 += dz0 * vpz_w
                score1 += dz1 * vpz_w
        except Exception:
            pass

    return Rw_des if score0 <= score1 else Rw1


# -----------------------------
# Phase 2: Anchor translation
# -----------------------------

def _resolve_anchor_target_world(s_cam) -> Vector:
    """
    World anchor reference point:
      - if s_cam.anchor_target_obj is set -> its origin in world space
      - else -> World origin (0,0,0)
    """
    try:
        obj = getattr(s_cam, "anchor_target_obj", None)
        if obj is not None and isinstance(obj, bpy.types.Object):
            return obj.matrix_world.to_translation().copy()
    except Exception:
        pass
    return Vector((0.0, 0.0, 0.0))


def _phase2_anchor_translation(context, cam_obj, s_cam) -> None:
    """
    Phase 2: Translation only.

    Goal:
      - Place the camera in world space (location only) such that the user’s
        *metric* reference is respected.

    Policy:
      - ZBOT is the reference base at the chosen target world point (world origin
        or selected object origin).
      - ZTOP is ZBOT + (0, 0, unit_height_zbot_ztop) in world space.

    Implementation:
      - If a valid unit height and ZTOP UV exist, solve camera translation by
        intersecting the two rays (ZBOT and ZTOP) with the two world points.
      - Fall back to the legacy behavior (anchor_distance along the ZBOT ray)
        when the metric constraint is unavailable or degenerate.
    """
    if cam_obj is None or s_cam is None or context is None:
        return
    if not bool(getattr(s_cam, "has_anchor", False)):
        return

    cam_data = getattr(cam_obj, "data", None)
    if cam_data is None:
        return

    # --- Gather UVs and principal point used for the solve ---
    zb_uv = Vector(s_cam.z_bottom_uv)
    zt_uv = Vector(getattr(s_cam, "z_top_uv", s_cam.z_bottom_uv))
    pp_uv = Vector(
        getattr(s_cam, "pp_solve_uv", s_cam.principal_uv)
        if getattr(s_cam, "pp_solve_lock", True)
        else s_cam.principal_uv
    )

    # --- Build camera-space rays (intrinsics) ---
    ray0_cam = _anchor_uv_to_cam_ray_dir_intrinsics(zb_uv, pp_uv, cam_data, context.scene)
    if ray0_cam is None:
        return
    ray1_cam = _anchor_uv_to_cam_ray_dir_intrinsics(zt_uv, pp_uv, cam_data, context.scene)

    # Convert to world directions using current camera rotation (post Phase 0/1 (+ trims))
    Rw = cam_obj.matrix_world.to_3x3()
    r0 = (Rw @ ray0_cam)
    if r0.length < 1e-12:
        return
    r0.normalize()

    r1 = None
    if ray1_cam is not None:
        r1 = (Rw @ ray1_cam)
        if r1.length >= 1e-12:
            r1.normalize()
        else:
            r1 = None

    # --- Resolve reference world points ---
    p0 = _resolve_anchor_target_world(s_cam)  # ZBOT base at target
    # Metric height (ZBOT -> ZTOP) in meters
    try:
        H = float(getattr(s_cam, "unit_height_zbot_ztop", 0.0))
    except Exception:
        H = 0.0
    p1 = p0 + Vector((0.0, 0.0, H))

    # --- Metric solve (preferred) ---
    cam_loc_new = None
    t0 = None

    metric_ok = (r1 is not None) and (H > 1e-9) and ((zt_uv - zb_uv).length > 1e-12)
    if metric_ok:
        # Solve: p0 - t0*r0 == p1 - t1*r1  ->  t0*r0 - t1*r1 = (p0 - p1)
        a = r0
        b = r1
        c = (p0 - p1)

        aa = a.dot(a)
        bb = b.dot(b)
        ab = a.dot(b)
        ac = a.dot(c)
        bc = b.dot(c)

        # System:
        # [ aa  -ab ] [t0] = [ ac ]
        # [ ab  -bb ] [t1]   [ bc ]
        det = (aa * (-bb)) - ((-ab) * ab)  # = -(aa*bb - ab^2)
        if abs(det) > 1e-12:
            t0_sol = ((ac * (-bb)) - ((-ab) * bc)) / det
            t1_sol = ((aa * bc) - (ab * ac)) / det

            if t0_sol > 1e-9 and t1_sol > 1e-9:
                c0 = p0 - (a * t0_sol)
                c1 = p1 - (b * t1_sol)
                cam_loc_new = (c0 + c1) * 0.5
                t0 = t0_sol

    # --- Legacy fallback (distance along ZBOT ray) ---
    if cam_loc_new is None:
        try:
            d = float(getattr(s_cam, "anchor_distance", 5.0))
        except Exception:
            d = 5.0
        if d < 1e-6:
            d = 1e-6
        cam_loc_new = p0 - (r0 * d)
        t0 = d

    # --- Apply camera translation ---
    Mw = cam_obj.matrix_world.copy()
    Mw.translation = cam_loc_new
    with sl3_internal_edit_scope():
        cam_obj.matrix_world = Mw


# -----------------------------
# Live update (orientation only)
# -----------------------------



def sl3_live_update(context, cam_obj, s_cam, settings) -> None:
    """
    Live solve (incremental):

    Phase 0:
      Roll-align camera so projected WORLD Z direction matches the drawn center Z post.

    Phase 1:
      Yaw/Pitch from VPx/VPy derived strictly from paired X/Y ray families.

    Near-horizon contract:
      - If PP is too close to the VP horizon, we HOLD orientation & roll to preserve Z+.

    Fine Tune:
      - Apply per-camera trims AFTER the solver result (including HOLD mode),
        but never allow trims to break Z+.
    """
    if cam_obj is None or s_cam is None or context is None:
        return
    if not bool(getattr(s_cam, "has_anchor", False)):
        return

    cam_data = getattr(cam_obj, "data", None)
    if cam_data is None:
        return

    ensure_default_outer_z(s_cam)
    # --- Gather UVs ---
    zb_uv = Vector(s_cam.z_bottom_uv)  # Anchor == Z-bottom
    zt_uv = Vector(s_cam.z_top_uv)

    x1_uv = Vector(s_cam.x_end_uv)
    x2_uv = Vector(s_cam.x2_end_uv)
    y1_uv = Vector(s_cam.y_end_uv)
    y2_uv = Vector(s_cam.y2_end_uv)

    vp_x_uv = _line_intersection_2d(zb_uv, x1_uv, zt_uv, x2_uv)
    vp_y_uv = _line_intersection_2d(zb_uv, y1_uv, zt_uv, y2_uv)

    pp_uv = Vector(getattr(s_cam, 'pp_solve_uv', s_cam.principal_uv) if getattr(s_cam, 'pp_solve_lock', True) else s_cam.principal_uv)

    # Horizon stabilization weight + effective PP
    horizon_w = 1.0
    pp_eff_uv = pp_uv.copy()

    if vp_x_uv is not None and vp_y_uv is not None:
        try:
            min_d = float(getattr(settings, "pp_horizon_min_dist", 0.015))
        except Exception:
            min_d = 0.015
        try:
            max_d = float(getattr(settings, "pp_horizon_max_dist", 0.080))
        except Exception:
            max_d = 0.080
        pp_eff_uv, horizon_w = _stabilize_principal_point_near_horizon(pp_uv, vp_x_uv, vp_y_uv, min_d, max_d)

    # Threshold for "danger zone" hold
    try:
        HOLD_W = float(getattr(settings, "pp_horizon_hold_w", 0.15))
    except Exception:
        HOLD_W = 0.15

    q_prev_des = _read_prev_desired_quat(cam_obj)
    q_last_stable = _read_last_stable_quat(cam_obj)

    # ------------------------------------------------------------
    # Near-horizon HOLD: preserve Z+ at all costs (no new solve)
    # ------------------------------------------------------------
    if float(horizon_w) < float(HOLD_W):
        if q_last_stable is not None:
            loc = cam_obj.matrix_world.to_translation()
            Rw_cur = cam_obj.matrix_world.to_3x3()
            q_cur = Rw_cur.to_quaternion()

            # Ensure continuity and enforce Z+ hemisphere by rejecting any inverted target
            q_des = _ensure_quat_continuity(q_cur, q_last_stable)
            Rw_des = q_des.to_matrix()
            if _up_dot_world(Rw_des) < 0.0:
                # If somehow last_stable got corrupted, flip it back to Z+ using candidate flip
                Rw_flip = _make_candidate_flip(Rw_des)
                if Rw_flip is not None and _up_dot_world(Rw_flip) >= 0.0:
                    q_des = Rw_flip.to_quaternion()
                    q_des = _ensure_quat_continuity(q_cur, q_des)

            # Slow, stable motion (or essentially static) in the singular zone
            base_alpha = float(getattr(settings, "live_xy_smoothing", 0.35)) if hasattr(settings, "live_xy_smoothing") else 0.35
            alpha_eff = max(0.03, min(0.18, base_alpha * 0.35))

            q_new = _slerp_quat(q_cur, q_des, alpha_eff)
            Rw_hold = q_new.to_matrix()

            Mw_new = Rw_hold.to_4x4()
            Mw_new.translation = loc
            with sl3_internal_edit_scope():
                cam_obj.matrix_world = Mw_new

            # Keep continuity target steady (base desired, no trims in cache)
            _write_prev_desired_quat(cam_obj, q_des)

        if getattr(context, "area", None):
            context.area.tag_redraw()
        return


    # ---- VPz (measured) from additional Z constraints (diagnostic + scoring only) ----
    vpz_measured_uv = _compute_vpz_measured_uv(s_cam)
    try:
        if vpz_measured_uv is not None:
            cam_obj['sl3_vpz_measured_uv'] = [float(vpz_measured_uv.x), float(vpz_measured_uv.y)]
        else:
            if 'sl3_vpz_measured_uv' in cam_obj:
                del cam_obj['sl3_vpz_measured_uv']
    except Exception:
        pass

    # ---- Phase 0: Roll from Z post (lightly damped) ----
    desired_z_dir = _screen_dir_from_uv(zb_uv, zt_uv)
    if desired_z_dir is not None:
        M_inv = cam_obj.matrix_world.inverted_safe()
        world_z = Vector((0.0, 0.0, 1.0))
        v_cam_z = (M_inv.to_3x3() @ world_z)

        current_z_dir = _project_dir_cam_to_screen(v_cam_z)
        if current_z_dir is not None:
            a_des = atan2(desired_z_dir.y, desired_z_dir.x)
            a_cur = atan2(current_z_dir.y, current_z_dir.x)
            delta = _wrap_pi(a_des - a_cur)

            roll_w = 0.20 + 0.80 * float(horizon_w)
            delta *= roll_w

            if abs(delta) > 1e-6:
                loc = cam_obj.matrix_world.to_translation()
                Rw = cam_obj.matrix_world.to_3x3()
                axis_world = Rw @ Vector((0.0, 0.0, -1.0))  # camera forward axis in world
                rot3 = Matrix.Rotation(delta, 3, axis_world)
                newRw = rot3 @ Rw
                newMw = newRw.to_4x4()
                newMw.translation = loc
                cam_obj.matrix_world = newMw

    # ---- Phase 1: Yaw/Pitch from VPx/VPy ----
    if vp_x_uv is None or vp_y_uv is None:
        if getattr(context, "area", None):
            context.area.tag_redraw()
        return

    # Intrinsics-based VP rays
    rx_des_cam = _uv_to_cam_ray_dir_intrinsics(vp_x_uv, pp_eff_uv, cam_data, context.scene)
    ry_des_cam = _uv_to_cam_ray_dir_intrinsics(vp_y_uv, pp_eff_uv, cam_data, context.scene)
    if rx_des_cam is None or ry_des_cam is None:
        return

    # If VPz is available, treat it as a constraint: build the basis from (VPx, VPz).
    # This is the parity switch with Perspective Plotter: VPz becomes authoritative for pitch/tilt.
    basis = None
    if vpz_measured_uv is not None:
        rz_des_cam = _uv_to_cam_ray_dir_intrinsics(vpz_measured_uv, pp_eff_uv, cam_data, context.scene)
        if rz_des_cam is not None:
            basis = _orthonormalize_xz(rx_des_cam, rz_des_cam, ry_des_cam)

    # Fallback to legacy VPx/VPy-only basis when VPz is unavailable/degenerate.
    if basis is None:
        basis = _orthonormalize_xy(rx_des_cam, ry_des_cam)

    if basis is None:
        return
    x_cam_des, y_cam_des, z_cam_des = basis

    # world->cam desired, then invert to cam->world
    R_world_to_cam_des = Matrix((
        (x_cam_des.x, y_cam_des.x, z_cam_des.x),
        (x_cam_des.y, y_cam_des.y, z_cam_des.y),
        (x_cam_des.z, y_cam_des.z, z_cam_des.z),
    ))
    R_cam_to_world_des = R_world_to_cam_des.transposed()

    # Current rotation
    loc = cam_obj.matrix_world.to_translation()
    Rw_cur = cam_obj.matrix_world.to_3x3()
    q_cur = Rw_cur.to_quaternion()

    # HARD Z+ branch selection + continuity
    Rw_des_sel = _select_rotation_continuous_zplus(Rw_cur, R_cam_to_world_des, q_prev_des, vpz_measured_uv, pp_eff_uv, cam_data, context.scene)
    q_des = Rw_des_sel.to_quaternion()

    # Hemisphere continuity relative to current (for smooth slerp)
    q_des = _ensure_quat_continuity(q_cur, q_des)

    # Smooth update (slightly damped near horizon)
    base_alpha = float(getattr(settings, "live_xy_smoothing", 0.35)) if hasattr(settings, "live_xy_smoothing") else 0.35
    alpha_min = 0.08
    alpha_eff = (alpha_min * base_alpha) + (base_alpha * (1.0 - alpha_min) * float(horizon_w))

    q_new = _slerp_quat(q_cur, q_des, alpha_eff)
    Rw_new = q_new.to_matrix()

    # Final safety: enforce Z+ after smoothing (rare but possible if q_new crosses)
    if _up_dot_world(Rw_new) < 0.0:
        Rw_new = q_des.to_matrix()

    Mw_new = Rw_new.to_4x4()
    Mw_new.translation = loc
    with sl3_internal_edit_scope():
                cam_obj.matrix_world = Mw_new

    # Update caches: store BASE desired (no trims)
    _write_prev_desired_quat(cam_obj, q_des)
    _write_last_stable_quat(cam_obj, q_des)

    if getattr(context, "area", None):
        context.area.tag_redraw()


# -----------------------------
# Solve pipeline (entrypoint)
# -----------------------------

def sl3_solve_pipeline(context, cam_obj, s_cam, settings) -> None:
    """
    Authoritative solve pipeline.

    Phase 0/1: orientation (sl3_live_update)
    Phase 2: anchor translation - move camera location only so ZBOT ray hits target point

    UX rule:
      - While settings.is_live_mode is True (editing), DO NOT run Phase 2 translation.
        This prevents violent world shifts during PP/handle drags.
      - Phase 2 should be applied on accept/finalize when is_live_mode becomes False.

    FOC rule:
      - Solve focal length ONLY on accept/finalize (is_live_mode == False).
      - After applying focal length, rerun Phase 0/1 once (intrinsics changed),
        then apply Phase 2 translation (still finalize-only).
    """
    if cam_obj is None or s_cam is None or context is None:
        return
    if not bool(getattr(s_cam, "has_anchor", False)):
        return

    # Phase 0/1: rotation only (includes trims application)
    sl3_live_update(context, cam_obj, s_cam, settings)

    # Finalize-only work: FOC solve + translation
    if not bool(getattr(settings, "is_live_mode", False)):
        cam_data = getattr(cam_obj, "data", None)

        # --- FOCAL LENGTH SOLVE (finalize-only) ---
        if cam_data is not None:
            zb_uv = Vector(s_cam.z_bottom_uv)
            zt_uv = Vector(s_cam.z_top_uv)

            x1_uv = Vector(s_cam.x_end_uv)
            x2_uv = Vector(s_cam.x2_end_uv)
            y1_uv = Vector(s_cam.y_end_uv)
            y2_uv = Vector(s_cam.y2_end_uv)

            vp_x_uv = _line_intersection_2d(zb_uv, x1_uv, zt_uv, x2_uv)
            vp_y_uv = _line_intersection_2d(zb_uv, y1_uv, zt_uv, y2_uv)

            pp_uv = Vector(getattr(s_cam, 'pp_solve_uv', s_cam.principal_uv) if getattr(s_cam, 'pp_solve_lock', True) else s_cam.principal_uv)

            if vp_x_uv is not None and vp_y_uv is not None:
                f_new = _solve_focal_length_mm_from_vps(vp_x_uv, vp_y_uv, pp_uv, cam_data, context.scene)
                if f_new is not None:
                    # Record computed focal for diagnostics (even if we reject it)
                    try:
                        s_cam.lens_preset_last_solved_mm = float(f_new)
                    except Exception:
                        pass

                    # Manual focal in Refinement remains authoritative: if auto focal is off, do not apply
                    if bool(getattr(s_cam, "foc_auto", True)):
                        apply_focal = True

                        # Lens Preset Mapping guardrail (soft bounds; never hard-lock focal length)
                        try:
                            mapping_key = getattr(s_cam, "lens_preset_mapping", "UNKNOWN")
                            if sl3_lens_preset_is_outlier(mapping_key, float(f_new)):
                                p = sl3_get_lens_preset(mapping_key)
                                apply_focal = False
                                try:
                                    s_cam.lens_preset_outlier = True
                                    s_cam.lens_preset_outlier_message = (
                                        f"Solved focal {float(f_new):.0f}mm outside preset soft range "
                                        f"({float(p.get('soft_min', 0.0)):.0f}–{float(p.get('soft_max', 0.0)):.0f}mm). "
                                        "Check constraints (or choose Default (Auto))."
                                    )
                                except Exception:
                                    pass
                            else:
                                try:
                                    s_cam.lens_preset_outlier = False
                                    s_cam.lens_preset_outlier_message = ""
                                except Exception:
                                    pass
                        except Exception:
                            pass

                        if apply_focal:
                            try:
                                # Apply optional auto-focal trim (micro-adjust) if present
                                trim = 0.0
                                try:
                                    trim = float(getattr(s_cam, 'foc_trim_mm', 0.0))
                                except Exception:
                                    trim = 0.0
                                cam_data.lens = float(f_new + trim)
                            except Exception:
                                pass

                            # Rerun orientation once under the new intrinsics (finalize-only)
                            sl3_live_update(context, cam_obj, s_cam, settings)
                    # else: foc_auto is off -> skip applying solved focal (manual remains authoritative)

        # --- Phase 2: translation only (finalize-only, per UX gating) ---
        _phase2_anchor_translation(context, cam_obj, s_cam)
        # Mark that a committed camera match has been applied (handles adjusted + camera relocated)
        try:
            s_cam.has_camera_match = True
        except Exception:
            pass

        # Snapshot the committed (roll-neutral) base camera state for post-solve refinements.
        try:
            Mw = cam_obj.matrix_world.copy()
            # base loc
            try:
                s_cam.match_base_cam_loc = Mw.to_translation().copy()
            except Exception:
                pass
            # base dist
            try:
                tgt = _resolve_anchor_target_world(s_cam)
                base_loc = Mw.to_translation()
                d = (base_loc - tgt).length
                if d > 1e-9:
                    s_cam.match_base_cam_dist = float(d)
            except Exception:
                pass
            # base matrix (16 floats)
            try:
                if hasattr(s_cam, 'match_base_cam_mw'):
                    v = [float(Mw[r][c]) for r in range(4) for c in range(4)]
                    s_cam.match_base_cam_mw = v
            except Exception:
                pass
        except Exception:
            pass


    if getattr(context, "area", None):
        context.area.tag_redraw()