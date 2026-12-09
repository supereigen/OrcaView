# -*- coding: utf-8 -*-
"""vendor.orcaview.camera —— 四元数转台相机（多 viewer 共用，消除 3+ 份复制）。

继承 vispy ArcballCamera，用四元数 R = Rx(pitch)·Rz(yaw) 驱动，无极点翻转、
连续旋转不跳变（任务书 3.9 第 8 条）。不改 vispy 源码。
"""
from __future__ import annotations

import math

import numpy as np

from vispy.scene.cameras import ArcballCamera
from vispy.util.quaternion import Quaternion


def wrap180(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def screen_to_world_delta(view, dp, *, anchor=None) -> np.ndarray:
    """把屏幕像素位移 dp=(dx, dy) 精确换算为世界坐标位移（免疫宽高比/翻转/相机轴与透视深度）。"""
    tr = view.scene.transform
    cam = getattr(view, "camera", None)
    fov = float(getattr(cam, "fov", 0.0) or 0.0)
    if fov > 1e-9 and cam is not None:
        ref = anchor if anchor is not None else getattr(cam, "center", (0.0, 0.0, 0.0))
        q = tr.map([float(ref[0]), float(ref[1]), float(ref[2]), 1.0])
        wq = q[3] if q[3] != 0 else 1.0
        sx, sy, sz = float(q[0] / wq), float(q[1] / wq), float(q[2] / wq)
        p0 = tr.imap([sx, sy, sz, 1.0])
        p1 = tr.imap([sx + float(dp[0]), sy + float(dp[1]), sz, 1.0])
    else:
        p0 = tr.imap([0.0, 0.0, 0.0, 1.0])
        p1 = tr.imap([float(dp[0]), float(dp[1]), 0.0, 1.0])
    w0 = p0[3] if p0[3] != 0 else 1.0
    w1 = p1[3] if p1[3] != 0 else 1.0
    return (np.asarray(p1[:3], dtype=np.float64) / w1
            - np.asarray(p0[:3], dtype=np.float64) / w0)


def pan_view(view, cur, last) -> None:
    """自由平移相机中心（分子跟随鼠标移动到窗口任意位置，不改动分子坐标）。"""
    dp = (float(last[0]) - float(cur[0]), float(last[1]) - float(cur[1]))
    w = screen_to_world_delta(view, dp)
    c = np.asarray(view.camera.center, dtype=np.float64)
    view.camera.center = tuple((c + w).tolist())


def rotate_around_pivot(view, pivot, dyaw: float, dpitch: float) -> None:
    """在屏幕当前位置原地绕 3D 枢轴点（分子重心）做屏幕空间增量四元数旋转：

    - 任意姿态（包括翻转 180° 倒置）下左右/上下拖动方向始终跟随光标，绝不反转、无万向锁；
    - 不闪现回窗口正中、不绕窗口中心公转——旋转前后 pivot 的屏幕像素坐标误差 < 1e-4 px。
    """
    cam = view.camera
    if pivot is None:
        cam.rotate_screen(dyaw, dpitch)
        return
    pv = np.asarray(pivot, dtype=np.float64)
    tr = view.scene.transform
    q0 = tr.map(pv)
    w0 = q0[3] if q0[3] != 0 else 1.0
    px0 = np.asarray(q0[:2], dtype=np.float64) / w0

    cam.rotate_screen(dyaw, dpitch)

    q1 = tr.map(pv)
    w1 = q1[3] if q1[3] != 0 else 1.0
    px1 = np.asarray(q1[:2], dtype=np.float64) / w1

    w = screen_to_world_delta(view, px1 - px0, anchor=pv)
    c = np.asarray(cam.center, dtype=np.float64)
    cam.center = tuple((c + w).tolist())


def roll_around_pivot(view, pivot, droll: float) -> None:
    """在屏幕当前位置原地绕屏幕视线 Z 轴滚转。"""
    cam = view.camera
    if pivot is None:
        cam.roll_screen(droll)
        return
    pv = np.asarray(pivot, dtype=np.float64)
    tr = view.scene.transform
    q0 = tr.map(pv)
    w0 = q0[3] if q0[3] != 0 else 1.0
    px0 = np.asarray(q0[:2], dtype=np.float64) / w0

    cam.roll_screen(droll)

    q1 = tr.map(pv)
    w1 = q1[3] if q1[3] != 0 else 1.0
    px1 = np.asarray(q1[:2], dtype=np.float64) / w1

    w = screen_to_world_delta(view, px1 - px0, anchor=pv)
    c = np.asarray(cam.center, dtype=np.float64)
    cam.center = tuple((c + w).tolist())


def screen_axes_world(view) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """返回当前屏幕坐标系在世界空间中的单位正交基 (u_right, u_up, u_out)。

    优先直接从 VisPy 3D 相机旋转矩阵提取正交基，彻底免疫极小 scale_factor 下的反投影下溢奇点。
    """
    cam = getattr(view, "camera", None)
    rot_fn = getattr(cam, "_get_rotation_tr", None) if cam is not None else None
    if callable(rot_fn):
        try:
            rot_m = np.asarray(rot_fn(), dtype=np.float64)[:3, :3]
            if rot_m.shape == (3, 3) and np.all(np.isfinite(rot_m)):
                u_right = rot_m[0].copy()
                u_up = rot_m[2].copy()
                nr = float(np.linalg.norm(u_right))
                nu = float(np.linalg.norm(u_up))
                if nr > 1e-12 and nu > 1e-12:
                    u_right /= nr
                    u_up /= nu
                    u_out = np.cross(u_right, u_up)
                    no = float(np.linalg.norm(u_out))
                    if no > 1e-12:
                        u_out /= no
                        return u_right, u_up, u_out
        except Exception:  # noqa: BLE001
            pass

    rx = screen_to_world_delta(view, (100.0, 0.0))
    dy = screen_to_world_delta(view, (0.0, 100.0))
    nrx = float(np.linalg.norm(rx))
    ndy = float(np.linalg.norm(dy))
    u_right = rx / nrx if nrx > 1e-12 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    u_up = (-dy / ndy) if ndy > 1e-12 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    u_out = np.cross(u_right, u_up)
    nz = float(np.linalg.norm(u_out))
    u_out = u_out / nz if nz > 1e-12 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
    return u_right, u_up, u_out


class QuatTurntableCamera(ArcballCamera):
    """四元数转台：初始视角与旧 TurntableCamera 一致，交互采用屏幕空间增量四元数（永不反转）。"""

    def __init__(self, fov: float = 25.0, yaw: float = 35.0, pitch: float = -12.0,
                 depth_value: float = 500.0, **kwargs):
        super().__init__(fov=fov, **kwargs)
        # VisPy 默认 depth_value=1e6 在正交投影下仅剩 ~0.12 A 深度精度，会导致键穿球与高亮闪烁；
        # 设为 500.0（覆盖 [-500, +500] A，24-bit 深度精度提升 2000x 至 0.00006 A）彻底根除 Z-fighting。
        self.depth_value = float(depth_value)
        self.yaw = yaw
        self.pitch = pitch
        self.apply_view()

    def viewbox_mouse_event(self, event):
        return

    def set_view(self, yaw: float, pitch: float) -> None:
        self.yaw = wrap180(yaw)
        self.pitch = wrap180(pitch)
        self.apply_view()

    def rotate_screen(self, dyaw: float, dpitch: float) -> None:
        """屏幕空间增量四元数旋转（左乘 dq * q）：任意倒置/俯视姿态下左右拖动均顺手不反向。"""
        dq_y = Quaternion.create_from_axis_angle(
            math.radians(dyaw), 0.0, 1.0, 0.0)
        dq_p = Quaternion.create_from_axis_angle(
            math.radians(dpitch), 1.0, 0.0, 0.0)
        self._quaternion = (dq_p * dq_y * self._quaternion).normalize()
        self.view_changed()

    def roll_screen(self, droll: float) -> None:
        """屏幕视线 Z 轴增量滚转（左乘 dq_z * q）：绕屏幕平面法线原地旋转。"""
        dq_z = Quaternion.create_from_axis_angle(
            math.radians(droll), 0.0, 0.0, 1.0)
        self._quaternion = (dq_z * self._quaternion).normalize()
        self.view_changed()

    def apply_view(self) -> None:
        qy = Quaternion.create_from_axis_angle(
            math.radians(self.yaw), 0.0, 1.0, 0.0)
        qp = Quaternion.create_from_axis_angle(
            math.radians(self.pitch), 1.0, 0.0, 0.0)
        self._quaternion = qp * qy
        self.view_changed()


def measure_px_per_angstrom(view) -> float:
    """测量当前视图中世界空间 1.0 Å 对应的精确屏幕像素数（用于无缝跨画布保持缩放尺寸）。"""
    try:
        d = screen_to_world_delta(view, (100.0, 0.0))
        ang = float(np.linalg.norm(d))
        if np.isfinite(ang) and ang > 1e-9:
            return 100.0 / ang
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def set_camera_fov_seamless(view, new_fov: float, *, anchor=None) -> float:
    """无缝切换正交 (fov=0°) 与透视 (fov=10°~45°) 投影，自动补偿 scale_factor 保持视觉尺寸零跳变。"""
    cam = getattr(view, "camera", None)
    if cam is None:
        return 0.0
    target_fov = 0.0 if float(new_fov) <= 0.5 else float(np.clip(new_fov, 10.0, 45.0))
    cur_fov = float(getattr(cam, "fov", 0.0) or 0.0)
    if abs(cur_fov - target_fov) < 1e-4:
        return target_fov

    px_before = 0.0
    try:
        d0 = screen_to_world_delta(view, (100.0, 0.0), anchor=anchor)
        ang0 = float(np.linalg.norm(d0))
        if np.isfinite(ang0) and ang0 > 1e-9:
            px_before = 100.0 / ang0
    except Exception:  # noqa: BLE001
        px_before = 0.0

    if hasattr(cam, "_distance"):
        cam._distance = None
    cam.fov = target_fov
    cam.view_changed()

    if px_before > 1e-6:
        try:
            d1 = screen_to_world_delta(view, (100.0, 0.0), anchor=anchor)
            ang1 = float(np.linalg.norm(d1))
            if np.isfinite(ang1) and ang1 > 1e-9:
                px_after = 100.0 / ang1
                ratio = px_after / px_before
                if np.isfinite(ratio) and 0.1 < ratio < 10.0 and abs(ratio - 1.0) > 1e-4:
                    cam.scale_factor = float(cam.scale_factor) * ratio
                    cam.view_changed()
        except Exception:  # noqa: BLE001
            pass
    return target_fov


def copy_camera_state(src_cam, dst_cam) -> None:
    """无损复制 QuatTurntableCamera 视角（旋转四元数、中心、缩放与深度范围）。"""
    if src_cam is None or dst_cam is None:
        return
    dst_cam.center = tuple(float(x) for x in src_cam.center)
    dst_cam.scale_factor = float(src_cam.scale_factor)
    if hasattr(src_cam, "depth_value") and hasattr(dst_cam, "depth_value"):
        dst_cam.depth_value = float(src_cam.depth_value)
    if hasattr(src_cam, "yaw") and hasattr(dst_cam, "yaw"):
        dst_cam.yaw = float(src_cam.yaw)
    if hasattr(src_cam, "pitch") and hasattr(dst_cam, "pitch"):
        dst_cam.pitch = float(src_cam.pitch)
    q = getattr(src_cam, "_quaternion", None)
    if q is not None and hasattr(dst_cam, "_quaternion"):
        dst_cam._quaternion = Quaternion(float(q.w), float(q.x), float(q.y), float(q.z))
    dst_cam.view_changed()


def snapshot_camera(cam) -> dict | None:
    """把相机视角序列化为纯数据快照（用于重新载入同名文档后无损还原视角）。"""
    if cam is None:
        return None
    try:
        snap = {
            "center": tuple(float(x) for x in cam.center),
            "scale_factor": float(cam.scale_factor),
            "depth_value": float(getattr(cam, "depth_value", 500.0)),
            "yaw": float(getattr(cam, "yaw", 35.0)),
            "pitch": float(getattr(cam, "pitch", -12.0)),
        }
        q = getattr(cam, "_quaternion", None)
        if q is not None:
            snap["quat"] = (float(q.w), float(q.x), float(q.y), float(q.z))
        return snap
    except Exception:  # noqa: BLE001
        return None


def restore_camera(cam, snap: dict | None) -> bool:
    """将 ``snapshot_camera`` 生成的快照写回相机；成功返回 True。"""
    if cam is None or not snap:
        return False
    try:
        cam.center = tuple(snap["center"])
        cam.scale_factor = float(snap["scale_factor"])
        if hasattr(cam, "depth_value"):
            cam.depth_value = float(snap.get("depth_value", 500.0))
        if hasattr(cam, "yaw"):
            cam.yaw = float(snap.get("yaw", 35.0))
        if hasattr(cam, "pitch"):
            cam.pitch = float(snap.get("pitch", -12.0))
        quat = snap.get("quat")
        if quat is not None and hasattr(cam, "_quaternion"):
            cam._quaternion = Quaternion(*[float(v) for v in quat])
        cam.view_changed()
        return True
    except Exception:  # noqa: BLE001
        return False


# 自动适配视野：小分子保留适度留白，大分子按屏幕投影包围盒填满约 80% 画面
AUTOFIT_FILL = 0.80
AUTOFIT_MIN_EXTENT = 7.0


def fit_view_to_coords(view, coords, radii=None, *, fill: float = AUTOFIT_FILL,
                       min_extent: float = AUTOFIT_MIN_EXTENT) -> tuple[np.ndarray, float] | None:
    """按当前相机朝向下分子在屏幕平面上的真实投影包围盒计算居中点与 scale_factor。

    仅调整显示（相机中心 / 缩放），绝不修改分子坐标；同时考虑画布宽高比与原子显示半径，
    使大分子不再因三维对角线估算而显得过小，小分子也不会被放大到铺满全屏。
    返回 ``(center_world, scale_factor)``；无法计算时返回 None。
    """
    pts = np.asarray(coords, dtype=np.float64).reshape(-1, 3)
    if not len(pts) or not np.all(np.isfinite(pts)):
        return None
    if radii is None:
        pad = np.full(len(pts), 0.6, dtype=np.float64)
    else:
        pad = np.asarray(radii, dtype=np.float64).reshape(-1)
        if len(pad) != len(pts):
            pad = np.full(len(pts), float(np.mean(pad)) if len(pad) else 0.6)
    u_right, u_up, u_out = screen_axes_world(view)
    mean = pts.mean(axis=0)
    rel = pts - mean
    px = rel @ u_right
    py = rel @ u_up
    x_lo, x_hi = float(np.min(px - pad)), float(np.max(px + pad))
    y_lo, y_hi = float(np.min(py - pad)), float(np.max(py + pad))
    ext_x = max(1e-3, x_hi - x_lo)
    ext_y = max(1e-3, y_hi - y_lo)
    center = mean + u_right * (0.5 * (x_lo + x_hi)) + u_up * (0.5 * (y_lo + y_hi))

    size = getattr(view, "size", None)
    try:
        w, h = float(size[0]), float(size[1])
    except Exception:  # noqa: BLE001
        w, h = 800.0, 600.0
    if w < 2.0 or h < 2.0:
        w, h = 800.0, 600.0
    fill = float(np.clip(fill, 0.3, 0.98))
    # VisPy fov=0：scale_factor 等于画布较短边方向的可见世界尺寸
    if w >= h:
        need = max(ext_y, ext_x * h / w)
    else:
        need = max(ext_x, ext_y * w / h)
    sf = max(need / fill, float(min_extent))
    return center, float(sf)
