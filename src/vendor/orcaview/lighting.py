# -*- coding: utf-8 -*-
"""vendor.orcaview.lighting —— MatCap 球对称渲染（独立漫反射 + 加算白色高光）。

设计依据（任务书 3.9 第 9 条 / D-08）：
- 真实光源有方向偏好，与「任意视角球对称、无黑暗面」物理互斥；
- 采用屏幕空间法线 MatCap：在顶点着色器用 doc2scene 构造严格正交的相机基
  (cam_right, cam_up, cam_front)，把世界空间法线投影到各向同性的视图空间，
  不受窗口宽高比、缩放、正交/透视投影影响，也不需要 Python 侧逐帧更新 uniform；
- 双通道 MatCap 贴图：
  - R 通道 = 漫反射/环境光照倍率（乘在原子基色上，按真实球面 nz 柔和过渡到轮廓）
  - G 通道 = 独立白色镜面高光（直接加算到片元色，使碳等深色原子也能呈现清脆陶瓷高光）
  - B 通道 = 轮廓细微提亮/压暗辅助（保留扩展）
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from vispy.gloo import IndexBuffer, Texture2D, VertexBuffer
from vispy.scene.visuals import create_visual_node
from vispy.visuals import CompoundVisual, Visual
from vispy.visuals.filters import Filter
from vispy.visuals.shaders import Function, Varying


STUDIO_LIGHT_RIGS: dict[str, dict] = {
    "standard": {
        "key_xy": (-0.36, 0.42),
        "ambient_scale": 1.00,
        "spec_gain": 1.00,
        "fill_ratio": 0.30,
        "rim_ratio": 0.16,
    },
    "shadowless": {
        "key_xy": (-0.22, 0.24),
        "ambient_scale": 1.32,
        "spec_gain": 0.62,
        "fill_ratio": 0.48,
        "rim_ratio": 0.24,
    },
    "rim_sculpt": {
        "key_xy": (-0.54, 0.38),
        "ambient_scale": 0.82,
        "spec_gain": 1.18,
        "fill_ratio": 0.22,
        "rim_ratio": 0.38,
    },
    "single_key": {
        "key_xy": (-0.34, 0.38),
        "ambient_scale": 0.78,
        "spec_gain": 1.05,
        "fill_ratio": 0.00,
        "rim_ratio": 0.00,
    },
}


def resolve_studio_light_vectors(
    key_xy: tuple[float, float] = (-0.36, 0.42),
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """由 2D 球面光位坐标 (kx, ky) 生成视图空间单位三点光源向量 (key, fill, rim)。"""
    kx = float(key_xy[0])
    ky = float(key_xy[1])
    r = float(np.hypot(kx, ky))
    if r > 0.92:
        kx *= 0.92 / r
        ky *= 0.92 / r
    kz = float(np.sqrt(max(0.08, 1.0 - kx * kx - ky * ky)))
    k_vec = np.array([kx, ky, kz], dtype=np.float32)
    k_vec /= max(1e-6, float(np.linalg.norm(k_vec)))

    f_vec = np.array([-0.75 * kx + 0.18, -0.75 * ky - 0.05, 0.82], dtype=np.float32)
    f_vec /= max(1e-6, float(np.linalg.norm(f_vec)))

    r_vec = np.array([-0.35 * kx - 0.06, -0.58, 0.78], dtype=np.float32)
    r_vec /= max(1e-6, float(np.linalg.norm(r_vec)))
    return (
        (float(k_vec[0]), float(k_vec[1]), float(k_vec[2])),
        (float(f_vec[0]), float(f_vec[1]), float(f_vec[2])),
        (float(r_vec[0]), float(r_vec[1]), float(r_vec[2])),
    )


def _invalidate_canvas_draw_order(visual) -> None:
    """VisPy Node.order 修改不会清空 SceneCanvas._draw_order 缓存；必须显式失效以确保半透明层排序立即生效。"""
    if visual is None:
        return
    cv = getattr(visual, "canvas", None)
    draw_order = getattr(cv, "_draw_order", None) if cv is not None else None
    if isinstance(draw_order, dict):
        draw_order.clear()


def make_matcap_texture(size: int = 512,
                        specular_strength: float = 0.52,
                        shininess: float = 36.0,
                        *,
                        ambient: float = 0.36,
                        key_gain: float = 0.52,
                        fill_gain: float = 0.16,
                        rim_floor: float = 0.88,
                        rim_power: float = 0.45,
                        diff_min: float = 0.38,
                        diff_max: float = 1.06,
                        outline_ink: float = 0.0,
                        outline_thresh: float = 0.30,
                        outline_width: float = 0.24,
                        key_dir: tuple[float, float, float] | None = None,
                        fill_dir: tuple[float, float, float] | None = None,
                        ambient_scale: float = 1.0,
                        fill_scale: float = 1.0,
                        bright_beads: bool = False) -> np.ndarray:
    """生成三通道 MatCap 球体贴图（float32 RGBA）。

    坐标约定：u ∈ [0, 1] 对应 nx ∈ [-1, 1]（左→右），
              v ∈ [0, 1] 对应 ny ∈ [-1, 1]（下→上）。
    R 通道：漫反射系数（乘算到物体基色）；
    G 通道：白色镜面高光（加算到最终颜色，深色原子同样有清脆高光）；
    B 通道：轮廓描边权重（0 = 无描边，>0 时在球边缘压暗勾勒出版级外轮廓）。
    """
    lin = np.linspace(-1.0, 1.0, size, dtype=np.float32)
    nx, ny = np.meshgrid(lin, lin)
    r2 = nx * nx + ny * ny
    r2_clamped = np.minimum(r2, 1.0)
    nz = np.sqrt(np.maximum(0.0, 1.0 - r2_clamped))

    # 视图空间柔光方向：左上前主光 + 右下前补光（全在视图空间固定 → 绝对球对称，且可与轨道同步调光）
    k_dir = (
        np.array(key_dir, dtype=np.float32)
        if key_dir is not None
        else np.array([-0.36, 0.42, 0.833], dtype=np.float32)
    )
    k_dir /= max(1e-6, float(np.linalg.norm(k_dir)))
    f_dir = (
        np.array(fill_dir, dtype=np.float32)
        if fill_dir is not None
        else np.array([0.45, -0.35, 0.822], dtype=np.float32)
    )
    f_dir /= max(1e-6, float(np.linalg.norm(f_dir)))

    ndotl_key = np.maximum(0.0, nx * k_dir[0] + ny * k_dir[1] + nz * k_dir[2])
    ndotl_fill = np.maximum(0.0, nx * f_dir[0] + ny * f_dir[1] + nz * f_dir[2])

    # 柔和半球漫反射
    amb_eff = float(ambient) * float(ambient_scale)
    fill_eff = float(fill_gain) * float(fill_scale)
    diffuse = amb_eff + key_gain * (ndotl_key ** 0.85) + fill_eff * ndotl_fill
    rim = rim_floor + (1.0 - rim_floor) * (nz ** rim_power)
    diff_lo = min(float(diff_max), float(diff_min) * min(1.15, max(0.35, float(ambient_scale))))
    diffuse = np.clip(diffuse * rim, diff_lo, max(float(diff_max), amb_eff * 1.05))

    # Blinn-Phong 白色镜面高光（半程向量 H = normalize(k_dir + eye(0,0,1))）
    h_vec = k_dir + np.array([0.0, 0.0, 1.0], dtype=np.float32)
    h_vec /= np.linalg.norm(h_vec)
    ndoth = np.maximum(0.0, nx * h_vec[0] + ny * h_vec[1] + nz * h_vec[2])
    spec_sharp = (ndoth ** shininess) * specular_strength
    spec_soft = (ndoth ** 8.0) * (specular_strength * 0.14)
    specular = np.clip(spec_sharp + spec_soft, 0.0, 0.90)

    if bright_beads:
        # Four compact reflections on the spheres. Retain diffuse shading
        # and the user-controlled reflection strength of the existing rig.
        lobes = np.zeros_like(nz)
        for x, y, weight in ((-.36,.60,.80), (.36,.45,.69), (-.45,-.44,.64), (0.,0.,.78)):
            z = np.sqrt(1. - x*x - y*y)
            lobes += weight * np.maximum(0., nx*x + ny*y + nz*z) ** shininess
        specular = np.clip(lobes * specular_strength * .91, 0., .95)

    # 可选顶刊极细轮廓描边（Science / Nature / Goodsell / Edgy 风格清晰边线）
    if outline_ink > 0.0:
        w = max(0.04, float(outline_width))
        edge = np.clip((float(outline_thresh) - nz) / w, 0.0, 1.0)
        outline = (edge * edge * (3.0 - 2.0 * edge)) * float(outline_ink)
    else:
        outline = np.zeros_like(nz)

    tex = np.zeros((size, size, 4), dtype=np.float32)
    tex[..., 0] = diffuse
    tex[..., 1] = specular
    tex[..., 2] = np.clip(outline, 0.0, 0.85)
    tex[..., 3] = 1.0
    return tex


_VERTEX = """
void prepare_matcap() {
    vec4 pos_scene = $render2scene(gl_Position);
    pos_scene /= pos_scene.w;

    vec4 normal_scene = $visual2scene(vec4($normal, 1.0));
    vec4 origin_scene = $visual2scene(vec4(0.0, 0.0, 0.0, 1.0));
    normal_scene /= normal_scene.w;
    origin_scene /= origin_scene.w;
    vec3 n_scene = normalize(normal_scene.xyz - origin_scene.xyz);

    vec4 o_doc = $scene2doc(origin_scene);
    o_doc /= o_doc.w;

    vec4 p_c = $doc2scene(o_doc);
    vec4 p_r = $doc2scene(o_doc + vec4(1.0, 0.0, 0.0, 0.0));
    vec4 p_u = $doc2scene(o_doc + vec4(0.0, -1.0, 0.0, 0.0));
    vec3 c3 = p_c.xyz / p_c.w;
    vec3 cam_right = normalize(p_r.xyz / p_r.w - c3);
    vec3 cam_up = normalize(p_u.xyz / p_u.w - c3);
    vec3 cam_front = normalize(cross(cam_right, cam_up));

    $v_nview = vec3(
        dot(n_scene, cam_right),
        dot(n_scene, cam_up),
        dot(n_scene, cam_front)
    );
    $v_view_z = dot(pos_scene.xyz - $u_scene_center, cam_front);
}
"""

_FRAGMENT = """
void shade_matcap() {
    vec3 n = normalize($v_nview);
    if (!gl_FrontFacing) {
        n = -n;
    }
    vec2 uv = clamp(n.xy * 0.49 + 0.5, 0.01, 0.99);
    vec4 m = texture2D($u_matcap, uv);
    vec3 shaded = gl_FragColor.rgb * m.r + vec3(m.g * $u_spec_scale * $u_spec_gain);
    if (m.b > 0.001) {
        shaded = mix(shaded, vec3(0.08, 0.11, 0.16), m.b);
    }
    if ($u_depth_cue > 0.001) {
        float rim = 1.0 - smoothstep(0.02, 0.19, abs(n.z));
        shaded = mix(shaded, vec3(0.075, 0.10, 0.15), 0.22 * rim * clamp($u_depth_cue, 0.0, 1.0));
        float fog_t = clamp((0.65 * $u_scene_radius - $v_view_z) / max(0.5, 1.85 * $u_scene_radius), 0.0, 1.0);
        float fog = smoothstep(0.0, 1.0, fog_t) * clamp($u_depth_cue, 0.0, 1.0);
        shaded = mix(shaded, $u_background, 0.76 * fog);
    }
    gl_FragColor.rgb = clamp(shaded, 0.0, 1.0);
}
"""


def _material_matcap_params(material: str) -> dict:
    if material == "ceramic":
        return {"specular_strength": 0.62, "shininess": 24.0}
    if material == "graphite_satin":
        return {
            "specular_strength": 0.26, "shininess": 12.0,
            "ambient": 0.30, "key_gain": 0.66, "fill_gain": 0.08,
            "rim_floor": 0.76, "rim_power": 0.52, "diff_min": 0.30, "diff_max": 1.06,
            "outline_ink": 0.0,
        }
    if material == "nature_matte":
        return {
            "specular_strength": 0.14, "shininess": 16.0,
            "ambient": 0.46, "key_gain": 0.44, "fill_gain": 0.18,
            "rim_floor": 0.80, "rim_power": 0.55, "diff_min": 0.44, "diff_max": 1.04,
            "outline_ink": 0.22,
        }
    if material == "science_minimal":
        return {
            "specular_strength": 0.24, "shininess": 28.0,
            "ambient": 0.44, "key_gain": 0.48, "fill_gain": 0.16,
            "rim_floor": 0.82, "rim_power": 0.50, "diff_min": 0.42, "diff_max": 1.06,
            "outline_ink": 0.46,
        }
    if material == "cylview":
        return {
            "specular_strength": 0.76, "shininess": 28.0,
            "ambient": 0.42, "key_gain": 0.50, "fill_gain": 0.20,
            "rim_floor": 0.86, "rim_power": 0.40, "diff_min": 0.42, "diff_max": 1.08,
            "outline_ink": 0.10,
        }
    if material == "metallic":
        return {
            "specular_strength": 0.84, "shininess": 52.0,
            "ambient": 0.34, "key_gain": 0.58, "fill_gain": 0.18,
            "rim_floor": 0.78, "rim_power": 0.48, "diff_min": 0.34, "diff_max": 1.08,
            "outline_ink": 0.20,
        }
    if material == "goodsell":
        return {
            "specular_strength": 0.06, "shininess": 16.0,
            "ambient": 0.66, "key_gain": 0.32, "fill_gain": 0.08,
            "rim_floor": 0.92, "rim_power": 0.35, "diff_min": 0.62, "diff_max": 1.02,
            "outline_ink": 0.80, "outline_thresh": 0.36, "outline_width": 0.13,
        }
    if material == "edgy":
        return {
            "specular_strength": 0.0, "shininess": 16.0,
            "ambient": 0.44, "key_gain": 0.50, "fill_gain": 0.12,
            "rim_floor": 0.84, "rim_power": 0.45, "diff_min": 0.42, "diff_max": 1.02,
            "outline_ink": 0.70, "outline_thresh": 0.40, "outline_width": 0.22,
        }
    if material == "hard_plastic":
        return {
            "specular_strength": 0.66, "shininess": 56.0,
            "ambient": 0.42, "key_gain": 0.52, "fill_gain": 0.14,
            "rim_floor": 0.90, "rim_power": 0.40, "diff_min": 0.44, "diff_max": 1.08,
            "outline_ink": 0.0,
        }
    if material == "tan_opaque":
        return {
            "specular_strength": 0.86, "shininess": 64.0,
            "ambient": 0.24, "key_gain": 0.68, "fill_gain": 0.18,
            "rim_floor": 0.78, "rim_power": 0.48, "diff_min": 0.24, "diff_max": 1.08,
            "outline_ink": 0.76, "outline_thresh": 0.35, "outline_width": 0.18,
        }
    if material == "cyan_beads":
        return dict(bright_beads=True, specular_strength=.94, shininess=49.,
                    ambient=.26, key_gain=.63, fill_gain=.31, rim_floor=.62,
                    rim_power=.64, diff_min=.25, diff_max=1.14)
    if material == "vmd_glossy":
        return {
            "specular_strength": 0.92, "shininess": 62.0,
            "ambient": 0.20, "key_gain": 0.72, "fill_gain": 0.18,
            "rim_floor": 0.72, "rim_power": 0.52, "diff_min": 0.20, "diff_max": 1.08,
            "outline_ink": 0.14, "outline_thresh": 0.24, "outline_width": 0.14,
        }
    return {}


@lru_cache(maxsize=4)
def _static_matcap(material):
    # Cache only the CPU data (at most 16 MiB). Each GL context owns its texture.
    image = make_matcap_texture(size=512, **_material_matcap_params(material))
    image.flags.writeable = False
    return image


def _matcap_texture(
    material,
    *,
    size: int = 512,
    key_dir=None,
    fill_dir=None,
    ambient_scale: float = 1.0,
    fill_scale: float = 1.0,
) -> Texture2D:
    if size == 512 and key_dir is None and fill_dir is None and ambient_scale == fill_scale == 1.0:
        return Texture2D(_static_matcap(str(material)), interpolation="linear")
    params = _material_matcap_params(str(material))
    tex = make_matcap_texture(
        size=size,
        key_dir=key_dir,
        fill_dir=fill_dir,
        ambient_scale=ambient_scale,
        fill_scale=fill_scale,
        **params,
    )
    return Texture2D(tex, interpolation="linear")


class MatcapFilter(Filter):
    """MatCap 球对称渲染 Filter：双通道（漫反射乘算 + 白色高光加算）+ 自适应深度雾化与参数化灯光联动。"""

    def __init__(self, spec_scale: float = 1.0, *, depth_cue=0.0,
                 background=(1.0, 1.0, 1.0), material="standard",
                 scene_center=(0.0, 0.0, 0.0), scene_radius: float = 4.0, shader_normal=None,
                 shader_disk=None):
        vfunc = Function(_VERTEX)
        fragment = _FRAGMENT
        if shader_disk is not None:
            fragment = fragment.replace("if (!gl_FrontFacing)", """
    if ($disk.z > 0.5) {
        n = vec3($disk.xy, sqrt(max(0., 1. - dot($disk.xy, $disk.xy))));
    } else if (!gl_FrontFacing)""")
        ffunc = Function(fragment)
        if shader_disk is not None:
            ffunc["disk"] = shader_disk
        self._nview_varying = Varying('v_matcap_nview', 'vec3')
        self._vz_varying = Varying('v_matcap_vz', 'float')
        vfunc['v_nview'] = self._nview_varying
        ffunc['v_nview'] = self._nview_varying
        vfunc['v_view_z'] = self._vz_varying
        ffunc['v_view_z'] = self._vz_varying

        self._normals = VertexBuffer(np.zeros((0, 3), dtype=np.float32))
        self._normals_cache = None
        self._matcap = None
        self._material = material
        self._spec_scale = float(spec_scale)
        self._spec_gain = 1.0
        dc = float(depth_cue)
        self._depth_cue = 0.28 if dc > 2.0 else float(np.clip(dc, 0.0, 1.0))
        self._background = tuple(float(c) for c in background[:3])
        self._scene_center = tuple(float(c) for c in scene_center[:3])
        self._scene_radius = max(1.0, float(scene_radius))
        self._key_dir = None
        self._fill_dir = None
        self._ambient_scale = 1.0
        self._fill_scale = 1.0

        self._shader_normal = shader_normal
        vfunc['normal'] = self._normals if shader_normal is None else shader_normal
        vfunc['u_scene_center'] = self._scene_center
        ffunc['u_spec_scale'] = self._spec_scale
        ffunc['u_spec_gain'] = self._spec_gain
        ffunc['u_depth_cue'] = self._depth_cue
        ffunc['u_scene_radius'] = self._scene_radius
        ffunc['u_background'] = self._background
        super().__init__(vcode=vfunc, fcode=ffunc)

    def _attach(self, visual):
        super()._attach(visual)
        self.vshader['render2scene'] = visual.transforms.get_transform('render', 'scene')
        self.vshader['visual2scene'] = visual.transforms.get_transform('visual', 'scene')
        self.vshader['scene2doc'] = visual.transforms.get_transform('scene', 'document')
        self.vshader['doc2scene'] = visual.transforms.get_transform('document', 'scene')
        self.vshader['u_scene_center'] = self._scene_center
        if self._matcap is None:
            self._matcap = _matcap_texture(
                self._material,
                size=256 if self._key_dir is not None else 512,
                key_dir=self._key_dir,
                fill_dir=self._fill_dir,
                ambient_scale=self._ambient_scale,
                fill_scale=self._fill_scale,
            )
        self.fshader['u_matcap'] = self._matcap
        self.fshader['u_spec_scale'] = self._spec_scale
        self.fshader['u_spec_gain'] = self._spec_gain
        self.fshader['u_depth_cue'] = self._depth_cue
        self.fshader['u_scene_radius'] = self._scene_radius
        self.fshader['u_background'] = self._background
        if self._shader_normal is not None:
            return
        if self._visual.mesh_data is not None:
            self._on_data()
        visual.events.data_updated.connect(self._on_data)

    def set_scene_bounds(self, center: tuple[float, float, float], radius: float,
                         *, background: tuple[float, float, float] | None = None) -> None:
        self._scene_center = tuple(float(c) for c in center[:3])
        self._scene_radius = max(1.0, float(radius))
        self.vshader['u_scene_center'] = self._scene_center
        self.fshader['u_scene_radius'] = self._scene_radius
        if background is not None:
            self._background = tuple(float(c) for c in background[:3])
            self.fshader['u_background'] = self._background

    def set_depth_cue(self, strength: float, *,
                      center: tuple[float, float, float] | None = None,
                      radius: float | None = None,
                      background: tuple[float, float, float] | None = None) -> None:
        dc = float(strength)
        self._depth_cue = 0.28 if dc > 2.0 else float(np.clip(dc, 0.0, 1.0))
        self.fshader['u_depth_cue'] = self._depth_cue
        if center is not None or radius is not None or background is not None:
            self.set_scene_bounds(
                center if center is not None else self._scene_center,
                radius if radius is not None else self._scene_radius,
                background=background,
            )

    def set_light_rig(
        self,
        *,
        key_xy: tuple[float, float] = (-0.36, 0.42),
        ambient_scale: float = 1.0,
        spec_gain: float = 1.0,
        fill_ratio: float = 0.30,
    ) -> None:
        """< 0.6 ms 实时更新 256×256 MatCap 贴图，使分子球棍与轨道光源方向、环境光、高光完全同步。"""
        k_dir, f_dir, _ = resolve_studio_light_vectors(key_xy)
        self._key_dir = k_dir
        self._fill_dir = f_dir
        self._ambient_scale = float(np.clip(ambient_scale, 0.0, 2.0))
        self._spec_gain = float(np.clip(spec_gain, 0.0, 2.0))
        self._fill_scale = float(np.clip(fill_ratio / 0.30, 0.0, 2.0))
        params = _material_matcap_params(str(self._material))
        tex = make_matcap_texture(
            size=256,
            key_dir=self._key_dir,
            fill_dir=self._fill_dir,
            ambient_scale=self._ambient_scale,
            fill_scale=self._fill_scale,
            **params,
        )
        if self._matcap is None:
            self._matcap = Texture2D(tex, interpolation="linear")
            self.fshader['u_matcap'] = self._matcap
        else:
            self._matcap.set_data(tex)
        self.fshader['u_spec_gain'] = self._spec_gain

    def _on_data(self, event=None):
        if getattr(self, "_skip_auto_normals", False):
            return
        normals = self._visual.mesh_data.get_vertex_normals(indexed='faces')
        if normals is not self._normals_cache:
            self._normals_cache = normals
            self._normals.set_data(self._normals_cache, convert=True)

    def set_normals_fast(self, normals: np.ndarray) -> None:
        """直接更新 GPU 法线缓冲（跳过 MeshData.get_vertex_normals CPU 重算，动画热路径用）。"""
        arr = np.ascontiguousarray(normals, dtype=np.float32)
        self._normals_cache = arr
        self._normals.set_data(arr, convert=False)

    def set_normals_subdata(self, normals: np.ndarray, offset: int = 0) -> None:
        """按顶点偏移局部更新 GPU 法线缓冲（部分原子/键拖拽热路径用，避免全量上传）。"""
        arr = np.ascontiguousarray(normals, dtype=np.float32)
        if hasattr(self._normals, "set_subdata") and getattr(self._normals, "size", 0) >= offset + len(arr):
            self._normals.set_subdata(arr, offset=int(offset), copy=True)
            if self._normals_cache is not None and len(self._normals_cache) >= offset + len(arr):
                self._normals_cache[offset:offset + len(arr)] = arr
        else:
            if self._normals_cache is not None and len(self._normals_cache) >= offset + len(arr):
                self._normals_cache[offset:offset + len(arr)] = arr
                self._normals.set_data(self._normals_cache, convert=False)


def apply_matcap(mesh, camera=None, spec_scale: float = 1.0, *,
                 depth_cue=0.0, background=(1.0, 1.0, 1.0), material="standard",
                 scene_center=(0.0, 0.0, 0.0), scene_radius: float = 4.0) -> MatcapFilter:
    """给 mesh 应用 MatCap（替换默认 ShadingFilter）。"""
    if mesh.shading_filter is not None:
        try:
            mesh.detach(mesh.shading_filter)
        except Exception:  # noqa: BLE001
            pass
        mesh.shading_filter = None
    f = MatcapFilter(spec_scale, depth_cue=depth_cue, background=background,
                     material=material, scene_center=scene_center,
                     scene_radius=scene_radius, shader_normal=getattr(mesh, "shader_normal", None),
                     shader_disk=getattr(mesh, "shader_disk", None))
    mesh.attach(f)
    mesh.shading_filter = f
    return f


# ---------------------------------------------------------------- 发光大气层光晕 Filter

_HALO_VERTEX = """
void prepare_halo() {
    vec4 normal_scene = $visual2scene(vec4($normal, 1.0));
    vec4 origin_scene = $visual2scene(vec4(0.0, 0.0, 0.0, 1.0));
    normal_scene /= normal_scene.w;
    origin_scene /= origin_scene.w;
    vec3 n_scene = normalize(normal_scene.xyz - origin_scene.xyz);

    vec4 o_doc = $scene2doc(origin_scene);
    o_doc /= o_doc.w;

    vec4 p_c = $doc2scene(o_doc);
    vec4 p_r = $doc2scene(o_doc + vec4(1.0, 0.0, 0.0, 0.0));
    vec4 p_u = $doc2scene(o_doc + vec4(0.0, -1.0, 0.0, 0.0));
    vec3 c3 = p_c.xyz / p_c.w;
    vec3 cam_right = normalize(p_r.xyz / p_r.w - c3);
    vec3 cam_up = normalize(p_u.xyz / p_u.w - c3);
    vec3 cam_front = normalize(cross(cam_right, cam_up));

    $v_halo_n = vec3(
        dot(n_scene, cam_right),
        dot(n_scene, cam_up),
        dot(n_scene, cam_front)
    );
}
"""

_HALO_FRAGMENT = """
void shade_halo() {
    if (!gl_FrontFacing) {
        discard;
    }
    vec3 n = normalize($v_halo_n);
    float nz = clamp(abs(n.z), 0.0, 1.0);
    float outer_feather = smoothstep(0.0, 0.78, nz);
    float inner_window = 1.0 - 0.58 * smoothstep(0.76, 1.0, nz);
    float glow = pow(outer_feather, 1.45) * inner_window * $u_alpha;
    vec3 col = mix($u_color, $u_core, pow(outer_feather, 1.8) * 0.42);
    gl_FragColor = vec4(col, clamp(glow, 0.0, 0.85));
}
"""


class HaloFilter(Filter):
    """选中原子发光大气层光晕 Filter（纯 ASCII GLSL，零 Z-fighting）。

    包在原子外侧 ~1.62 倍半径的球壳上：外缘平滑羽化到透明，原子轮廓处呈现明亮发光
    气辉，正对镜头中心略微通透以清晰展示原原子材质与颜色。
    """

    def __init__(self,
                 color: tuple[float, float, float] = (0.06, 0.62, 1.0),
                 core: tuple[float, float, float] = (0.72, 0.94, 1.0),
                 alpha: float = 0.78):
        vfunc = Function(_HALO_VERTEX)
        ffunc = Function(_HALO_FRAGMENT)
        self._n_varying = Varying('v_halo_nview', 'vec3')
        vfunc['v_halo_n'] = self._n_varying
        ffunc['v_halo_n'] = self._n_varying

        self._normals = VertexBuffer(np.zeros((0, 3), dtype=np.float32))
        self._normals_cache = None
        vfunc['normal'] = self._normals
        ffunc['u_color'] = tuple(float(c) for c in color)
        ffunc['u_core'] = tuple(float(c) for c in core)
        ffunc['u_alpha'] = float(alpha)
        super().__init__(vcode=vfunc, fcode=ffunc)

    def _attach(self, visual):
        super()._attach(visual)
        self.vshader['visual2scene'] = visual.transforms.get_transform('visual', 'scene')
        self.vshader['scene2doc'] = visual.transforms.get_transform('scene', 'document')
        self.vshader['doc2scene'] = visual.transforms.get_transform('document', 'scene')
        if self._visual.mesh_data is not None:
            self._on_data()
        visual.events.data_updated.connect(self._on_data)

    def _on_data(self, event=None):
        if getattr(self, "_skip_auto_normals", False):
            return
        normals = self._visual.mesh_data.get_vertex_normals(indexed='faces')
        if normals is not self._normals_cache:
            self._normals_cache = normals
            self._normals.set_data(self._normals_cache, convert=True)

    def set_normals_fast(self, normals: np.ndarray) -> None:
        arr = np.ascontiguousarray(normals, dtype=np.float32)
        self._normals_cache = arr
        self._normals.set_data(arr, convert=False)


def apply_halo(mesh,
               color: tuple[float, float, float] = (0.06, 0.62, 1.0),
               core: tuple[float, float, float] = (0.72, 0.94, 1.0),
               alpha: float = 0.78) -> HaloFilter:
    """给选中高亮球应用发光大气层效果（translucent + depth_mask=False，零闪烁）。"""
    f = HaloFilter(color=color, core=core, alpha=alpha)
    mesh.attach(f)
    mesh.set_gl_state('translucent', depth_test=True, depth_mask=False)
    mesh.order = 10
    return f


# ---------------------------------------------------------------- 玻璃菲涅尔分子表面 Filter

_GLASS_VERTEX = """
void prepare_glass_surface() {
    vec4 pos_scene = $render2scene(gl_Position);
    pos_scene /= pos_scene.w;

    vec4 normal_scene = $visual2scene(vec4($normal, 1.0));
    vec4 origin_scene = $visual2scene(vec4(0.0, 0.0, 0.0, 1.0));
    normal_scene /= normal_scene.w;
    origin_scene /= origin_scene.w;
    vec3 n_scene = normalize(normal_scene.xyz - origin_scene.xyz);

    vec4 o_doc = $scene2doc(origin_scene);
    o_doc /= o_doc.w;

    vec4 p_c = $doc2scene(o_doc);
    vec4 p_r = $doc2scene(o_doc + vec4(1.0, 0.0, 0.0, 0.0));
    vec4 p_u = $doc2scene(o_doc + vec4(0.0, -1.0, 0.0, 0.0));
    vec3 c3 = p_c.xyz / p_c.w;
    vec3 cam_right = normalize(p_r.xyz / p_r.w - c3);
    vec3 cam_up = normalize(p_u.xyz / p_u.w - c3);
    vec3 cam_front = normalize(cross(cam_right, cam_up));

    $v_surf_n = vec3(
        dot(n_scene, cam_right),
        dot(n_scene, cam_up),
        dot(n_scene, cam_front)
    );
    $v_view_z = dot(pos_scene.xyz - $u_scene_center, cam_front);
}
"""

# 参数化分子表面 / 轨道等值面材质预设（支持 0..1 连续菲涅尔插值、GGX 微表面高光与双遍分层半透明）
def _matte(label, ambient, diffuse, spec, gloss, ao):
    return dict(label=label, ambient=ambient, diffuse=diffuse, spec_scale=spec,
                shininess=gloss, ao_strength=ao, outline=0., outline_width=.1, transmode=0.,
                base_alpha=1., fresnel_gain=0., fresnel_power=2., rim_bright=0.)


SURFACE_STYLE_PRESETS: dict[str, dict] = {
    "esp_clear_rim": dict(_matte("Clear rim", .78, .42, .58, 96., 0.),
                          esp_profile=1, transmode=1., outline=.90),
    "esp_deep_glass": dict(_matte("Deep glass", .285, .43, .15, 90., 0.),
                           esp_profile=2, transmode=1., outline=.50),
    "esp_glass": dict(_matte("Clear", .43, .63, .62, 65., .12),
                      transmode=.72, outline=.34, outline_width=.34, base_alpha=.55,
                      fresnel_gain=.86, fresnel_power=1.85, rim_bright=.04),
    "esp_spectrum": dict(_matte("Spectrum", .52, .54, .48, 72., .10),
                         transmode=.46, outline=.24, outline_width=.32, base_alpha=.77,
                         fresnel_gain=.52, fresnel_power=2.10, rim_bright=.03),
    "scientific": _matte("Scientific matte", .64, .40, .065, 18., .14),
    "studio": _matte("Soft studio", .50, .53, .15, 34., .24),
    "uniform": _matte("Uniform translucent", .68, .36, .07, 22., .11),
    "raw": _matte("Unlit colors", 1., 0., 0., 16., 0.),
    "vmd_semi_rb": {
        "label": "Translucent Red-Blue Gloss",
        "transmode": 0.22,
        "ambient": 0.22,
        "diffuse": 0.84,
        "spec_scale": 0.92,
        "shininess": 98.0,
        "outline": 0.12,
        "outline_width": 0.32,
        "base_alpha": 0.84,
        "fresnel_gain": 0.42,
        "fresnel_power": 1.85,
        "rim_bright": 0.04,
        "ao_strength": 0.24,
    },
    "vmd_classic_glossy": {
        "label": "经典红蓝亮釉",
        "transmode": 0.0,
        "ambient": 0.16,
        "diffuse": 0.88,
        "spec_scale": 0.98,
        "shininess": 115.0,
        "outline": 0.0,
        "outline_width": 0.30,
        "base_alpha": 1.0,
        "fresnel_gain": 0.0,
        "fresnel_power": 1.5,
        "rim_bright": 0.0,
        "ao_strength": 0.28,
    },
    "vmd_soft_artistic": {
        "label": "青绿柔和清漆",
        "transmode": 0.0,
        "ambient": 0.32,
        "diffuse": 0.78,
        "spec_scale": 0.92,
        "shininess": 130.0,
        "outline": 0.16,
        "outline_width": 0.34,
        "base_alpha": 0.76,
        "fresnel_gain": 0.0,
        "fresnel_power": 1.5,
        "rim_bright": 0.0,
        "ao_strength": 0.16,
    },
    "vmd_bright_cy": {
        "label": "亮青明黄高光",
        "transmode": 0.0,
        "ambient": 0.30,
        "diffuse": 0.82,
        "spec_scale": 0.64,
        "shininess": 84.0,
        "outline": 0.34,
        "outline_width": 0.32,
        "base_alpha": 0.88,
        "fresnel_gain": 0.0,
        "fresnel_power": 1.5,
        "rim_bright": 0.0,
        "ao_strength": 0.18,
    },
    "vmd_modern_cool": {
        "label": "靛蓝雾灰丝绒",
        "transmode": 0.0,
        "ambient": 0.28,
        "diffuse": 0.86,
        "spec_scale": 0.08,
        "shininess": 10.0,
        "outline": 0.0,
        "outline_width": 0.25,
        "base_alpha": 0.84,
        "fresnel_gain": 0.0,
        "fresnel_power": 1.5,
        "rim_bright": 0.0,
        "ao_strength": 0.40,
    },
    "fresnel_glass": {
        "label": "玻璃菲涅尔",
        "transmode": 1.0,
        "ambient": 0.28,
        "diffuse": 0.66,
        "spec_scale": 0.58,
        "shininess": 48.0,
        "outline": 0.42,
        "outline_width": 0.45,
        "base_alpha": 0.24,
        "fresnel_gain": 1.24,
        "fresnel_power": 1.45,
        "rim_bright": 0.0,
        "ao_strength": 0.20,
    },
    "edgy_glass": {
        "label": "轮廓玻璃",
        "transmode": 1.0,
        "ambient": 0.26,
        "diffuse": 0.70,
        "spec_scale": 0.28,
        "shininess": 64.0,
        "outline": 0.46,
        "outline_width": 0.50,
        "base_alpha": 0.14,
        "fresnel_gain": 1.38,
        "fresnel_power": 1.65,
        "rim_bright": 0.0,
        "ao_strength": 0.22,
    },
    "glossy": {
        "label": "经典亮釉",
        "transmode": 0.0,
        "ambient": 0.06,
        "diffuse": 0.84,
        "spec_scale": 0.94,
        "shininess": 108.0,
        "outline": 0.0,
        "outline_width": 0.30,
        "base_alpha": 0.92,
        "fresnel_gain": 0.0,
        "fresnel_power": 1.6,
        "rim_bright": 0.0,
        "ao_strength": 0.36,
    },
    "soft_glossy": {
        "label": "柔和清漆",
        "transmode": 0.0,
        "ambient": 0.16,
        "diffuse": 0.74,
        "spec_scale": 0.90,
        "shininess": 124.0,
        "outline": 0.24,
        "outline_width": 0.36,
        "base_alpha": 0.76,
        "fresnel_gain": 0.0,
        "fresnel_power": 1.6,
        "rim_bright": 0.0,
        "ao_strength": 0.26,
    },
    "velvet_matte": {
        "label": "丝绒哑光",
        "transmode": 0.0,
        "ambient": 0.18,
        "diffuse": 0.88,
        "spec_scale": 0.08,
        "shininess": 10.0,
        "outline": 0.0,
        "outline_width": 0.25,
        "base_alpha": 0.84,
        "fresnel_gain": 0.0,
        "fresnel_power": 1.5,
        "rim_bright": 0.0,
        "ao_strength": 0.48,
    },
    "translucent": {
        "label": "柔和半透明",
        "transmode": 0.0,
        "ambient": 0.24,
        "diffuse": 0.72,
        "spec_scale": 0.46,
        "shininess": 32.0,
        "outline": 0.14,
        "outline_width": 0.35,
        "base_alpha": 0.76,
        "fresnel_gain": 0.0,
        "fresnel_power": 1.35,
        "rim_bright": 0.0,
        "ao_strength": 0.20,
    },
    "glass_bubble": {
        "label": "通透泡泡",
        "transmode": 1.0,
        "ambient": 0.30,
        "diffuse": 0.66,
        "spec_scale": 0.76,
        "shininess": 72.0,
        "outline": 0.18,
        "outline_width": 0.42,
        "base_alpha": 0.07,
        "fresnel_gain": 1.65,
        "fresnel_power": 2.60,
        "rim_bright": 0.30,
        "ao_strength": 0.0,
    },
    "vmd_classic_0011": {
        "label": "Glass Classic (0.0.11)",
        "transmode": 1.0,
        "ambient": 0.24,
        "diffuse": 0.70,
        "spec_scale": 0.58,
        "shininess": 48.0,
        "outline": 0.14,
        "outline_width": 0.34,
        "base_alpha": 0.52,
        "fresnel_gain": 0.46,
        "fresnel_power": 2.10,
        "rim_bright": 0.22,
        "ao_strength": 0.16,
    },
}

_GLASS_FRAGMENT = """
void shade_glass_surface() {
    if ($u_opacity <= 0.001) {
        discard;
    }
    if ($u_clip_enabled > 0.5 && $v_view_z > $u_clip_z) {
        discard;
    }
    if ($u_pass_mode > 1.5) {
        // Depth-only pass. Keep the same clipping plane as the colour pass.
        gl_FragColor = vec4(0.0);
        return;
    }
    if ($u_pass_mode < -0.5) {
        if (gl_FrontFacing) {
            discard;
        }
    } else if ($u_opacity < 0.995 && !gl_FrontFacing &&
               !($u_clip_enabled > 0.5 && $u_potential_map > 0.5 && $u_esp_profile > 0.5)) {
        discard;
    }

    float n_len2 = dot($v_surf_n, $v_surf_n);
    vec3 n = (n_len2 > 1e-10) ? ($v_surf_n * inversesqrt(n_len2)) : vec3(0.0, 0.0, 1.0);
    bool is_back = !gl_FrontFacing;
    if (is_back) {
        n = -n;
    }
    float nz = clamp(abs(n.z), 0.0, 1.0);

    // Parameterized 3-point studio lighting + hemisphere sky bounce
    vec3 l0 = normalize($u_light_key);
    vec3 l1 = normalize($u_light_fill);
    vec3 l2 = normalize($u_light_rim);
    float d0 = max(0.0, dot(n, l0));
    float d1 = max(0.0, dot(n, l1)) * $u_fill_ratio;
    float d2 = max(0.0, dot(n, l2)) * $u_rim_ratio;
    float sky = 0.5 + 0.5 * n.y;

    // Physical GGX (Trowbridge-Reitz) microfacet specular core + clearcoat tail
    vec3 h0 = normalize(l0 + vec3(0.0, 0.0, 1.0));
    vec3 h1 = normalize(l1 + vec3(0.0, 0.0, 1.0));
    float ndh0 = max(0.0, dot(n, h0));
    float ndh1 = max(0.0, dot(n, h1));
    float rough = clamp(sqrt(2.2 / (max(4.0, $u_shininess) + 2.0)), 0.11, 0.72);
    float ag2 = rough * rough;
    float denom0 = ndh0 * ndh0 * (ag2 - 1.0) + 1.0;
    float ggx0 = (ag2 * ag2) / max(1e-5, denom0 * denom0);
    float ag2_fill = min(0.65, ag2 * 1.65);
    float denom1 = ndh1 * ndh1 * (ag2_fill - 1.0) + 1.0;
    float ggx1 = (ag2_fill * ag2_fill) / max(1e-5, denom1 * denom1);
    float gloss_norm = mix(0.54, 1.0, clamp(($u_shininess - 8.0) / 56.0, 0.0, 1.0));
    float horizon0 = smoothstep(0.0, 0.22, d0);
    float horizon1 = smoothstep(0.0, 0.22, d1 + 1e-4) * clamp($u_fill_ratio * 2.5, 0.0, 1.0);
    float spec = (ggx0 * 0.88 * horizon0 + ggx1 * 0.20 * horizon1) * gloss_norm * $u_spec_scale * $u_spec_gain;
    if (is_back) {
        spec *= ($u_clip_enabled > 0.5 ? 0.34 : 0.18);
    }

    vec3 base_col = gl_FragColor.rgb;
    if ($u_diffuse == 0.0 && $u_spec_scale == 0.0) {
        float alpha = $u_pass_mode < -0.5 ? 0.0 : $u_opacity;
        gl_FragColor = vec4(base_col * alpha, alpha);
        return;
    }

    // Artistic transfer functions for a single front-facing ESP layer. Do
    // not let the far side of the molecule contribute a second field value.
    if ($u_potential_map > 0.5 && $u_esp_profile > 0.5) {
        bool clear = $u_esp_profile < 1.5;
        float p = $u_opacity >= .995 ? 1. : clamp($u_opacity, 0., 1.);
        float angle = max(0., 1. - nz*nz);
        float face = pow(p, clear ? 2.28 : 1.38);
        float grazing = 1. - pow(1. - p, 15.);
        float rimBlend = clear ? pow(angle, 1.73)
                               : .62 * (1. - pow(nz, 14.)) + .38*angle;
        float coverage = mix(face, grazing, rimBlend);
        float alpha = mix(p, coverage, clamp($u_transmode, 0., 1.));

        float k = dot(n, l0);
        float skyLight = max(0., k);
        float shade;
        if (clear) {
            shade = .78 * $u_ambient_scale + .42*nz + .36*skyLight + .18*n.x*n.y;
            shade *= 1. - .31*$u_outline*pow(1. - nz, 6.);
        } else {
            shade = .285*$u_ambient_scale + (1.13 - .665*nz)*nz + .082*skyLight
                    + .28*n.y*n.y + .15*n.y + .28*n.x*n.y - .105*n.x;
            shade *= 1. - .48*$u_outline*pow(1. - nz, 1.5);
        }
        vec3 led = normalize(vec3(.36, .54, .76));
        vec3 bounce = normalize(vec3(-.37, .69, .62));
        float gloss = max(4., $u_shininess);
        float spec1 = pow(max(dot(n, led), 0.), gloss*4.0);
        float spec2 = pow(max(dot(n, bounce), 0.), gloss*4.0);
        float highlight = (1.04*spec1 + .96*spec2 + .21*pow(ndh1, gloss*2.3))
                            * $u_spec_scale * $u_spec_gain;
        if (clear) {
            float kicker = max(0., dot(n, normalize(vec3(-.43, -.75, .50))));
            highlight += .55*pow(kicker, 3.*gloss)*$u_spec_scale*$u_spec_gain;
        }
        vec3 radiance = clamp(base_col * shade, 0., 1.);
        radiance = mix(radiance, vec3(1.), clamp(highlight, 0., .82));
        if ($u_depth_cue > 0.001) {
            float fog = clamp((.65*$u_scene_radius - $v_view_z) / max(.5,1.85*$u_scene_radius),0.,1.);
            radiance = mix(radiance, $u_background, .22*$u_depth_cue*fog);
        }
        gl_FragColor = vec4(radiance * alpha, alpha);
        return;
    }
    if ($u_potential_map > 0.5) {
        // Keep the zero crossing neutral. Work in linear light and use
        // directional fill rather than blackening the whole lower hemisphere.
        float edge = 1.0 - nz;
        float rim = edge * edge;
        float key = 0.5 * (dot(n, l0) + sqrt(dot(n, l0) * dot(n, l0) + 0.047));
        float bounce = (0.355 + 0.115 * nz + 0.105 * sky + 0.07 * n.x) * $u_ambient_scale;
        float shade = clamp(bounce + 0.435 * key + 0.215 * d1 + 0.34 * d2, 0.13, 1.02);
        float coat = sqrt(clamp($u_spec_scale, 0.0, 1.0));
        float sharp = 12.0 + 1.5 * $u_shininess;
        float keyLobe = pow(ndh0, 1.55 * sharp) + 0.11 * pow(ndh0, 0.26 * sharp);
        float fillLobe = pow(ndh1, 0.92 * sharp) * clamp(1.65 * $u_fill_ratio, 0.0, 1.0);
        float shine = clamp((keyLobe + 0.37 * fillLobe) * 0.62 * coat * $u_spec_gain, 0.0, 0.82);
        float outline = (0.16 + 0.56 * $u_outline) * rim;
        vec3 albedo = pow(max(base_col, vec3(0.)), vec3(2.2));
        vec3 radiance = mix(albedo * shade * (1.0 - outline), vec3(1.), shine);
        // Soft reflection from the upper right, stronger on glazed materials.
        vec3 panel = normalize(vec3(0.81, 0.42, 0.40));
        float bounceSpec = pow(max(0.,dot(n,panel)), 18.0 + 0.12*sharp);
        float reflected = 0.34*coat*bounceSpec + 0.075 * rim * (0.4 + 0.6 * sky);
        radiance += vec3(0.79, 0.89, 1.) * reflected * $u_spec_gain;
        vec3 col = pow(clamp(radiance, 0., 1.), vec3(1./2.2));
        if ($u_depth_cue > 0.001) {
            float fog = clamp((0.65 * $u_scene_radius - $v_view_z) / max(0.5,1.85 * $u_scene_radius),0.,1.);
            col = mix(col, $u_background, 0.22 * $u_depth_cue * fog);
        }
        float alpha = $u_opacity;
        if (alpha < 0.995) {
            float edgeAlpha = 1.24 * (1. - nz*nz) - 0.22;
            alpha += alpha * (1. - alpha) * $u_transmode * edgeAlpha;
            alpha = clamp(mix(alpha, 1., shine * 0.53), 0., 1.);
        }
        gl_FragColor = vec4(col * alpha, alpha);
        return;
    }
    float amb_eff = $u_ambient * $u_ambient_scale;
    float diff = clamp(amb_eff * (0.76 + 0.36 * sky) + $u_diffuse * (0.78 * d0 + 0.78 * d1 + 0.85 * d2), 0.08, 1.15);
    if (is_back) {
        diff *= ($u_clip_enabled > 0.5 ? 0.80 : 0.88);
    }
    float edge = smoothstep(max(0.01, 1.0 - $u_outline_width), 1.0, 1.0 - nz);
    // Saturated rim darkening (preserves vivid chromatic hue on light and dark backgrounds)
    vec3 rim_col = base_col * mix(vec3(0.42), base_col * 0.72, 0.65);
    vec3 lit = mix(base_col * diff, rim_col * max(0.35, diff), $u_outline * edge);

    float tm = clamp($u_transmode, 0.0, 1.0);
    float fres = pow(1.0 - nz, $u_fresnel_power);
    lit = mix(lit, vec3(1.0), tm * $u_rim_bright * fres);

    if ($u_depth_cue > 0.001) {
        float fog_t = clamp((0.65 * $u_scene_radius - $v_view_z) / max(0.5, 1.85 * $u_scene_radius), 0.0, 1.0);
        float fog = smoothstep(0.0, 1.0, fog_t) * clamp($u_depth_cue, 0.0, 1.0);
        lit = mix(lit, $u_background, 0.76 * fog);
        spec *= (1.0 - 0.65 * fog);
    }

    vec3 lit_c = clamp(lit, 0.0, 1.0);
    float r_spec = clamp(spec, 0.0, 1.0);

    if ($u_opacity >= 0.995) {
        vec3 col = mix(lit_c, vec3(1.0), r_spec);
        gl_FragColor = vec4(col, 1.0);
    } else {
        float a_uni = clamp($u_opacity + $u_outline * edge * 0.08 * (1.0 - $u_opacity), 0.02, 1.0);
        // Smooth cubic convergence to 1.0 eliminates the 98% -> 99% Fresnel cliff
        float eff_base = mix($u_base_alpha, 1.0, pow($u_opacity, 3.0));
        float rim_scale = min(1.0, $u_opacity * 1.35);
        float a_fres = clamp($u_opacity * eff_base + (1.0 - eff_base) * $u_fresnel_gain * fres * rim_scale, 0.02, 1.0);
        float a = mix(a_uni, a_fres, tm);
        if ($u_pass_mode < -0.5) {
            a *= ($u_clip_enabled > 0.5 ? 0.76 : 0.30);
        }
        // Two-layer dielectric clearcoat premultiplied blend: 0 <= premul_rgb <= out_a <= 1
        float out_a = clamp(a + r_spec * (1.0 - a), 0.0, 1.0);
        vec3 premul_rgb = vec3(r_spec) + (1.0 - r_spec) * lit_c * a;
        gl_FragColor = vec4(clamp(premul_rgb, 0.0, out_a), out_a);
    }
}
"""


class GlassSurfaceFilter(Filter):
    """出版级参数化分子表面/轨道等值面 Filter（GGX 微表面 + 连续菲涅尔 + 双遍背正分层半透明 + 统一灯光/景深/剖面）。"""

    def __init__(self, opacity: float = 0.58, spec_scale: float | None = None,
                 fresnel_power: float | None = None, *, style: str = "fresnel_glass",
                 _pass_mode: float = 1.0):
        vfunc = Function(_GLASS_VERTEX)
        ffunc = Function(_GLASS_FRAGMENT)
        self._n_varying = Varying('v_glass_surf_n', 'vec3')
        self._vz_varying = Varying('v_glass_vz', 'float')
        vfunc['v_surf_n'] = self._n_varying
        ffunc['v_surf_n'] = self._n_varying
        vfunc['v_view_z'] = self._vz_varying
        ffunc['v_view_z'] = self._vz_varying

        self._normals = VertexBuffer(np.zeros((0, 3), dtype=np.float32))
        self._normals_cache = None
        self._opacity = float(np.clip(opacity, 0.05, 1.0))
        self._style = style if style in SURFACE_STYLE_PRESETS else "fresnel_glass"
        cfg = SURFACE_STYLE_PRESETS[self._style]
        self._transmode = float(cfg["transmode"])
        self._ambient = float(cfg["ambient"])
        self._diffuse = float(cfg["diffuse"])
        self._spec_scale = float(cfg["spec_scale"] if spec_scale is None else spec_scale)
        self._shininess = float(cfg["shininess"])
        self._outline = float(cfg["outline"])
        self._outline_width = float(cfg["outline_width"])
        self._base_alpha = float(cfg["base_alpha"])
        self._fresnel_gain = float(cfg["fresnel_gain"])
        self._fresnel_power = float(cfg["fresnel_power"] if fresnel_power is None else fresnel_power)
        self._rim_bright = float(cfg["rim_bright"])

        # 材质微调覆盖项（None 表示跟随当前预设）
        self._override_shininess: float | None = None
        self._override_transmode: float | None = None
        self._override_outline: float | None = None

        # 统一摄影棚灯光 / 景深雾化 / 剖面裁剪状态
        k_dir, f_dir, r_dir = resolve_studio_light_vectors((-0.36, 0.42))
        self._light_key = k_dir
        self._light_fill = f_dir
        self._light_rim = r_dir
        self._ambient_scale = 1.0
        self._spec_gain = 1.0
        self._fill_ratio = 0.30
        self._rim_ratio = 0.16
        self._depth_cue = 0.0
        self._scene_center = (0.0, 0.0, 0.0)
        self._scene_radius = 4.0
        self._background = (1.0, 1.0, 1.0)
        self._clip_enabled = 0.0
        self._clip_z = 0.0
        self._pass_mode = float(_pass_mode)
        self._nearest_only = False
        self._base_order = 5

        self._mesh_ref = None
        self._depth_mesh_ref = None
        self._back_filter: GlassSurfaceFilter | None = None
        vfunc['normal'] = self._normals
        vfunc['u_scene_center'] = self._scene_center
        self._write_uniforms(ffunc)
        super().__init__(vcode=vfunc, fcode=ffunc)

    def _effective_shininess(self) -> float:
        return float(self._override_shininess if self._override_shininess is not None else self._shininess)

    def _effective_transmode(self) -> float:
        return float(self._override_transmode if self._override_transmode is not None else self._transmode)

    def _effective_outline(self) -> float:
        return float(self._override_outline if self._override_outline is not None else self._outline)

    def _write_uniforms(self, shader) -> None:
        shader['u_potential_map'] = float(self._nearest_only)
        shader['u_esp_profile'] = float(SURFACE_STYLE_PRESETS[self._style].get("esp_profile", 0))
        shader['u_opacity'] = self._opacity
        shader['u_transmode'] = self._effective_transmode()
        shader['u_ambient'] = self._ambient
        shader['u_diffuse'] = self._diffuse
        shader['u_spec_scale'] = self._spec_scale
        shader['u_shininess'] = self._effective_shininess()
        shader['u_outline'] = self._effective_outline()
        shader['u_outline_width'] = self._outline_width
        shader['u_base_alpha'] = self._base_alpha
        shader['u_fresnel_gain'] = self._fresnel_gain
        shader['u_fresnel_power'] = self._fresnel_power
        shader['u_rim_bright'] = self._rim_bright
        shader['u_light_key'] = self._light_key
        shader['u_light_fill'] = self._light_fill
        shader['u_light_rim'] = self._light_rim
        shader['u_ambient_scale'] = self._ambient_scale
        shader['u_spec_gain'] = self._spec_gain
        shader['u_fill_ratio'] = self._fill_ratio
        shader['u_rim_ratio'] = self._rim_ratio
        shader['u_depth_cue'] = self._depth_cue
        shader['u_scene_radius'] = self._scene_radius
        shader['u_background'] = self._background
        shader['u_clip_enabled'] = self._clip_enabled
        shader['u_clip_z'] = self._clip_z
        shader['u_pass_mode'] = self._pass_mode

    def _sync_back_filter_state(self) -> None:
        bf = self._back_filter
        if bf is None:
            return
        bf._opacity = self._opacity
        bf._style = self._style
        bf._transmode = self._transmode
        bf._ambient = self._ambient
        bf._diffuse = self._diffuse
        bf._spec_scale = self._spec_scale
        bf._shininess = self._shininess
        bf._outline = self._outline
        bf._outline_width = self._outline_width
        bf._base_alpha = self._base_alpha
        bf._fresnel_gain = self._fresnel_gain
        bf._fresnel_power = self._fresnel_power
        bf._rim_bright = self._rim_bright
        bf._override_shininess = self._override_shininess
        bf._override_transmode = self._override_transmode
        bf._override_outline = self._override_outline
        bf._light_key = self._light_key
        bf._light_fill = self._light_fill
        bf._light_rim = self._light_rim
        bf._ambient_scale = self._ambient_scale
        bf._spec_gain = self._spec_gain
        bf._fill_ratio = self._fill_ratio
        bf._rim_ratio = self._rim_ratio
        bf._depth_cue = self._depth_cue
        bf._scene_center = self._scene_center
        bf._scene_radius = self._scene_radius
        bf._background = self._background
        bf._clip_enabled = self._clip_enabled
        bf._clip_z = self._clip_z
        bf._pass_mode = 2.0 if self._nearest_only else -1.0
        bf.vshader['u_scene_center'] = bf._scene_center
        bf._write_uniforms(bf.fshader)

    def _attach(self, visual):
        super()._attach(visual)
        self._mesh_ref = visual
        self.vshader['render2scene'] = visual.transforms.get_transform('render', 'scene')
        self.vshader['visual2scene'] = visual.transforms.get_transform('visual', 'scene')
        self.vshader['scene2doc'] = visual.transforms.get_transform('scene', 'document')
        self.vshader['doc2scene'] = visual.transforms.get_transform('document', 'scene')
        self.vshader['u_scene_center'] = self._scene_center
        self._write_uniforms(self.fshader)
        if self._visual.mesh_data is not None:
            self._on_data()
        visual.events.data_updated.connect(self._on_data)

    def set_style(self, style: str, *, clear_overrides: bool = True) -> None:
        """零重建即时切换等值面光学材质。"""
        key = style if style in SURFACE_STYLE_PRESETS else "fresnel_glass"
        cfg = SURFACE_STYLE_PRESETS[key]
        self._style = key
        self._transmode = float(cfg["transmode"])
        self._ambient = float(cfg["ambient"])
        self._diffuse = float(cfg["diffuse"])
        self._spec_scale = float(cfg["spec_scale"])
        self._shininess = float(cfg["shininess"])
        self._outline = float(cfg["outline"])
        self._outline_width = float(cfg["outline_width"])
        self._base_alpha = float(cfg["base_alpha"])
        self._fresnel_gain = float(cfg["fresnel_gain"])
        self._fresnel_power = float(cfg["fresnel_power"])
        self._rim_bright = float(cfg["rim_bright"])
        if clear_overrides:
            self._override_shininess = None
            self._override_transmode = None
            self._override_outline = None
        self._write_uniforms(self.fshader)
        self._sync_back_filter_state()
        if self._nearest_only and self._clip_enabled:
            self._apply_gl_state(order=self._base_order)

    def set_material_overrides(
        self,
        *,
        shininess: float | None = None,
        transmode: float | None = None,
        outline: float | None = None,
    ) -> None:
        """微调当前材质的光泽锐度 (8..140)、边缘通透感 (0..1) 与轮廓描边 (0..1)；传 None 恢复预设值。"""
        self._override_shininess = None if shininess is None else float(np.clip(shininess, 4.0, 160.0))
        self._override_transmode = None if transmode is None else float(np.clip(transmode, 0.0, 1.0))
        self._override_outline = None if outline is None else float(np.clip(outline, 0.0, 1.0))
        self.fshader['u_shininess'] = self._effective_shininess()
        self.fshader['u_transmode'] = self._effective_transmode()
        self.fshader['u_outline'] = self._effective_outline()
        self._sync_back_filter_state()

    def set_light_rig(
        self,
        *,
        key_xy: tuple[float, float] = (-0.36, 0.42),
        ambient_scale: float = 1.0,
        spec_gain: float = 1.0,
        fill_ratio: float = 0.30,
        rim_ratio: float = 0.16,
    ) -> None:
        k_dir, f_dir, r_dir = resolve_studio_light_vectors(key_xy)
        self._light_key = k_dir
        self._light_fill = f_dir
        self._light_rim = r_dir
        self._ambient_scale = float(np.clip(ambient_scale, 0.0, 2.0))
        self._spec_gain = float(np.clip(spec_gain, 0.0, 2.0))
        self._fill_ratio = float(np.clip(fill_ratio, 0.0, 1.0))
        self._rim_ratio = float(np.clip(rim_ratio, 0.0, 1.0))
        self.fshader['u_light_key'] = self._light_key
        self.fshader['u_light_fill'] = self._light_fill
        self.fshader['u_light_rim'] = self._light_rim
        self.fshader['u_ambient_scale'] = self._ambient_scale
        self.fshader['u_spec_gain'] = self._spec_gain
        self.fshader['u_fill_ratio'] = self._fill_ratio
        self.fshader['u_rim_ratio'] = self._rim_ratio
        self._sync_back_filter_state()

    def set_scene_bounds(
        self,
        center: tuple[float, float, float],
        radius: float,
        *,
        background: tuple[float, float, float] | None = None,
    ) -> None:
        self._scene_center = tuple(float(c) for c in center[:3])
        self._scene_radius = max(1.0, float(radius))
        self.vshader['u_scene_center'] = self._scene_center
        self.fshader['u_scene_radius'] = self._scene_radius
        if background is not None:
            self._background = tuple(float(c) for c in background[:3])
            self.fshader['u_background'] = self._background
        self._sync_back_filter_state()

    def set_depth_cue(
        self,
        strength: float,
        *,
        center: tuple[float, float, float] | None = None,
        radius: float | None = None,
        background: tuple[float, float, float] | None = None,
    ) -> None:
        self._depth_cue = float(np.clip(strength, 0.0, 1.0))
        self.fshader['u_depth_cue'] = self._depth_cue
        if center is not None or radius is not None or background is not None:
            self.set_scene_bounds(
                center if center is not None else self._scene_center,
                radius if radius is not None else self._scene_radius,
                background=background,
            )
        else:
            self._sync_back_filter_state()

    def set_clip_plane(
        self,
        enabled: bool,
        clip_z: float = 0.0,
        *,
        center: tuple[float, float, float] | None = None,
        radius: float | None = None,
    ) -> None:
        self._clip_enabled = 1.0 if enabled else 0.0
        self._clip_z = float(clip_z)
        self.fshader['u_clip_enabled'] = self._clip_enabled
        self.fshader['u_clip_z'] = self._clip_z
        if center is not None or radius is not None:
            self.set_scene_bounds(
                center if center is not None else self._scene_center,
                radius if radius is not None else self._scene_radius,
            )
        else:
            self._sync_back_filter_state()
        self._apply_gl_state(order=self._base_order)

    def _on_data(self, event=None):
        if getattr(self, "_skip_auto_normals", False):
            return
        normals = self._visual.mesh_data.get_vertex_normals(indexed='faces')
        if normals is not self._normals_cache:
            self._normals_cache = normals
            self._normals.set_data(self._normals_cache, convert=True)
            if self._back_filter is not None:
                self._back_filter._skip_auto_normals = True
                self._back_filter.set_normals_fast(normals)

    def set_normals_fast(self, normals: np.ndarray) -> None:
        arr = np.ascontiguousarray(normals, dtype=np.float32)
        self._normals_cache = arr
        self._normals.set_data(arr, convert=False)
        if self._back_filter is not None:
            self._back_filter._skip_auto_normals = True
            self._back_filter._normals_cache = arr
            self._back_filter._normals.set_data(arr, convert=False)

    def attach_depth_prepass(self, depth_mesh, *, order: int = 5, nearest_only=False) -> None:
        """A quantitative map blends one visible contour, an orbital uses both shells."""
        self._nearest_only = nearest_only
        self.fshader['u_potential_map'] = float(nearest_only)
        self._depth_mesh_ref = depth_mesh
        if depth_mesh is not None:
            if getattr(depth_mesh, "shading_filter", None) is not None:
                try:
                    depth_mesh.detach(depth_mesh.shading_filter)
                except Exception:  # noqa: BLE001
                    pass
                depth_mesh.shading_filter = None
            bf = GlassSurfaceFilter(opacity=self._opacity, style=self._style, _pass_mode=-1.0)
            bf._skip_auto_normals = True
            depth_mesh.attach(bf)
            depth_mesh.shading_filter = bf
            self._back_filter = bf
            self._sync_back_filter_state()
            if self._normals_cache is not None and len(self._normals_cache):
                bf.set_normals_fast(self._normals_cache)
        self._apply_gl_state(order=order)

    def set_base_order(self, order: int) -> None:
        base = max(5, int(order))
        if base == self._base_order:
            mesh = self._mesh_ref
            depth_mesh = self._depth_mesh_ref
            if mesh is not None and mesh.order == base + 1 and (depth_mesh is None or depth_mesh.order == base):
                return
        self._apply_gl_state(order=base)

    def _apply_gl_state(self, *, order: int = 5) -> None:
        mesh = self._mesh_ref
        depth_mesh = self._depth_mesh_ref
        base_order = max(5, int(order))
        self._base_order = base_order
        if mesh is None:
            return
        premul_blend = ('one', 'one_minus_src_alpha', 'one', 'one_minus_src_alpha')
        if self._opacity >= 0.995:
            if depth_mesh is not None:
                depth_mesh.visible = False
                depth_mesh.order = base_order
            mesh.set_gl_state(
                'opaque', depth_test=True, depth_func='less',
                depth_mask=True, cull_face=False,
                color_mask=(True, True, True, True),
            )
            # 严禁回落到 order=0 与分子骨架 (order=1) 混排；固定 >=6 并利用硬件深度自然遮挡
            mesh.order = base_order + 1
        elif self._nearest_only and depth_mesh is not None:
            # A section may expose a back-facing wall. Still blend only the
            # closest surviving surface, like the CPU renderer.
            cut = self._clip_enabled and SURFACE_STYLE_PRESETS[self._style].get("esp_profile")
            cull = False if cut else 'back'
            # Record the first surface in front of the opaque skeleton, without
            # blending. Only its colour may reach the framebuffer on pass two.
            depth_mesh.set_gl_state(
                'opaque', depth_test=True, depth_func='less', depth_mask=True,
                cull_face=cull, color_mask=(False, False, False, False),
            )
            depth_mesh.order = base_order
            depth_mesh.visible = bool(mesh.visible)
            mesh.set_gl_state(
                'translucent', depth_test=True, depth_func='lequal',
                depth_mask=False, cull_face=cull, blend_func=premul_blend,
                color_mask=(True, True, True, True),
            )
            mesh.order = base_order + 1
        else:
            if depth_mesh is not None:
                depth_mesh.set_gl_state(
                    'translucent', depth_test=True, depth_func='less',
                    depth_mask=False, cull_face='front',
                    blend_func=premul_blend,
                    color_mask=(True, True, True, True),
                )
                depth_mesh.order = base_order
                depth_mesh.visible = bool(mesh.visible)
            mesh.set_gl_state(
                'translucent', depth_test=True, depth_func='less',
                depth_mask=False, cull_face='back',
                blend_func=premul_blend,
                color_mask=(True, True, True, True),
            )
            mesh.order = base_order + 1
        _invalidate_canvas_draw_order(mesh)
        if depth_mesh is not None:
            _invalidate_canvas_draw_order(depth_mesh)

    def set_opacity(self, opacity: float) -> None:
        self._opacity = float(np.clip(opacity, 0.05, 1.0))
        self.fshader['u_opacity'] = self._opacity
        if self._back_filter is not None:
            self._back_filter._opacity = self._opacity
            self._back_filter.fshader['u_opacity'] = self._opacity
        self._apply_gl_state(order=self._base_order)


def create_depth_prepass_mesh(mesh, *, order: int = 5):
    """为双遍半透明表面构造 Pass-1 背面内壳 Mesh（共享顶点色与解析法线，支持原地直写 GPU VBO）。"""
    from vispy.scene import visuals
    base_order = max(5, int(order))
    md = mesh.mesh_data
    verts = md.get_vertices()
    faces = md.get_faces()
    vcols = md.get_vertex_colors()
    if verts is not None and faces is not None:
        kwargs = {
            "vertices": np.asarray(verts, dtype=np.float32),
            "faces": faces,
            "shading": None,
        }
        if vcols is not None and len(vcols) == len(verts):
            kwargs["vertex_colors"] = np.asarray(vcols, dtype=np.float32)
        else:
            kwargs["color"] = mesh.color
        depth_mesh = visuals.Mesh(**kwargs)
    else:
        depth_mesh = visuals.Mesh(meshdata=md, color=mesh.color, shading=None)
    depth_mesh.set_gl_state(
        'translucent', depth_test=True, depth_func='less',
        depth_mask=False, cull_face='front',
        blend_func=('one', 'one_minus_src_alpha', 'one', 'one_minus_src_alpha'),
        color_mask=(True, True, True, True),
    )
    depth_mesh.order = base_order
    return depth_mesh


def update_orbital_mesh_fast(
    mesh,
    depth_mesh,
    flt,
    vertices: np.ndarray,
    faces: np.ndarray,
    vertex_colors: np.ndarray,
    explicit_normals: np.ndarray | None,
    *,
    style: str,
    opacity: float,
) -> bool:
    """原地直写 GPU VertexBuffer 更新双遍轨道网格（彻底绕开 VisPy MeshVisual._update_data 着色器重编译，~15 ms/帧）。"""
    if (
        mesh is None or flt is None or explicit_normals is None
        or getattr(mesh, "_data_changed", True)
        or (depth_mesh is not None and getattr(depth_mesh, "_data_changed", True))
    ):
        return False
    try:
        bc = mesh.shared_program.vert["base_color"]
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(bc, VertexBuffer):
        return False
    dbc = None
    if depth_mesh is not None:
        try:
            cand = depth_mesh.shared_program.vert["base_color"]
            if isinstance(cand, VertexBuffer):
                dbc = cand
        except Exception:  # noqa: BLE001
            dbc = None

    f = np.asarray(faces, dtype=np.intp)
    v = np.asarray(vertices, dtype=np.float32)
    c = np.asarray(vertex_colors, dtype=np.float32)
    vf = np.ascontiguousarray(v[f].reshape(-1, 3), dtype=np.float32)
    cf = np.ascontiguousarray(c[f].reshape(-1, 4), dtype=np.float32)
    if len(explicit_normals) != len(vf):
        return False

    flt._skip_auto_normals = True
    mesh._vertices.set_data(vf, convert=True)
    bc.set_data(cf, convert=True)
    if depth_mesh is not None:
        depth_mesh._vertices.set_data(vf, convert=True)
        if dbc is not None:
            dbc.set_data(cf, convert=True)
    flt.set_normals_fast(explicit_normals)
    if hasattr(flt, "set_style") and getattr(flt, "_style", None) != style:
        flt.set_style(style, clear_overrides=False)
    if hasattr(flt, "set_opacity") and abs(float(getattr(flt, "_opacity", -1.0)) - float(opacity)) > 1e-5:
        flt.set_opacity(opacity)
    return True


def apply_glass_surface(mesh, camera=None, opacity: float = 0.58,
                        spec_scale: float | None = None, *,
                        fresnel_power: float | None = None,
                        style: str = "fresnel_glass",
                        explicit_normals: np.ndarray | None = None,
                        depth_prepass_mesh=None, nearest_only=False,
                        order: int = 5) -> GlassSurfaceFilter:
    """给分子表面/轨道等值面应用出版级参数化着色，并按不透明度自动切换双遍半透明/实体 GL 状态。"""
    base_order = max(5, int(order))
    if mesh.shading_filter is not None:
        try:
            mesh.detach(mesh.shading_filter)
        except Exception:  # noqa: BLE001
            pass
        mesh.shading_filter = None
    f = GlassSurfaceFilter(opacity=opacity, spec_scale=spec_scale,
                           fresnel_power=fresnel_power, style=style)
    if explicit_normals is not None:
        f._skip_auto_normals = True
    mesh.attach(f)
    mesh.shading_filter = f
    if explicit_normals is not None:
        f.set_normals_fast(explicit_normals)
    if depth_prepass_mesh is not None:
        f.attach_depth_prepass(depth_prepass_mesh, order=base_order, nearest_only=nearest_only)
    else:
        f._apply_gl_state(order=base_order)
    return f


# ---------------------------------------------------------------- IndexedOrbitalVisual（P0-2 索引化双遍持久槽位）

_INDEXED_ORBITAL_VERT = """
varying vec3 v_surf_n;
varying float v_view_z;
varying float v_ao;

void main() {
    vec4 pos_local = vec4($a_position, 1.0);
    gl_Position = $transform(pos_local);

    vec4 pos_scene = $visual2scene(pos_local);
    pos_scene /= pos_scene.w;

    vec4 normal_scene = $visual2scene(vec4($a_normal, 1.0));
    vec4 origin_scene = $visual2scene(vec4(0.0, 0.0, 0.0, 1.0));
    normal_scene /= normal_scene.w;
    origin_scene /= origin_scene.w;
    vec3 n_diff = normal_scene.xyz - origin_scene.xyz;
    float nl2 = dot(n_diff, n_diff);
    vec3 n_scene = (nl2 > 1e-12) ? (n_diff * inversesqrt(nl2)) : vec3(0.0, 0.0, 1.0);

    vec4 o_doc = $scene2doc(origin_scene);
    o_doc /= o_doc.w;

    vec4 p_c = $doc2scene(o_doc);
    vec4 p_r = $doc2scene(o_doc + vec4(1.0, 0.0, 0.0, 0.0));
    vec4 p_u = $doc2scene(o_doc + vec4(0.0, -1.0, 0.0, 0.0));
    vec3 c3 = p_c.xyz / p_c.w;
    vec3 cam_right = normalize(p_r.xyz / p_r.w - c3);
    vec3 cam_up = normalize(p_u.xyz / p_u.w - c3);
    vec3 cam_front = normalize(cross(cam_right, cam_up));

    v_surf_n = vec3(
        dot(n_scene, cam_right),
        dot(n_scene, cam_up),
        dot(n_scene, cam_front)
    );
    v_view_z = dot(pos_scene.xyz - $u_scene_center, cam_front);
    v_ao = $a_ao;
}
"""

_INDEXED_ORBITAL_FRAG = """
varying vec3 v_surf_n;
varying float v_view_z;
varying float v_ao;

void main() {
    if ($u_opacity <= 0.001) {
        discard;
    }
    if ($u_clip_enabled > 0.5 && v_view_z > $u_clip_z) {
        discard;
    }
    if ($u_pass_mode < -0.5) {
        if (gl_FrontFacing) {
            discard;
        }
    } else if ($u_opacity < 0.995 && !gl_FrontFacing) {
        discard;
    }

    float n_len2 = dot(v_surf_n, v_surf_n);
    vec3 n = (n_len2 > 1e-10) ? (v_surf_n * inversesqrt(n_len2)) : vec3(0.0, 0.0, 1.0);
    bool is_back = !gl_FrontFacing;
    if (is_back) {
        n = -n;
    }
    float nz = clamp(abs(n.z), 0.0, 1.0);

    vec3 l0 = normalize($u_light_key);
    vec3 l1 = normalize($u_light_fill);
    vec3 l2 = normalize($u_light_rim);
    float d0 = max(0.0, dot(n, l0));
    float d1 = max(0.0, dot(n, l1)) * $u_fill_ratio;
    float d2 = max(0.0, dot(n, l2)) * $u_rim_ratio;
    float sky = 0.5 + 0.5 * n.y;

    vec3 h0 = normalize(l0 + vec3(0.0, 0.0, 1.0));
    vec3 h1 = normalize(l1 + vec3(0.0, 0.0, 1.0));
    float ndh0 = max(0.0, dot(n, h0));
    float ndh1 = max(0.0, dot(n, h1));
    float rough = clamp(sqrt(2.2 / (max(4.0, $u_shininess) + 2.0)), 0.11, 0.72);
    float ag2 = rough * rough;
    float denom0 = ndh0 * ndh0 * (ag2 - 1.0) + 1.0;
    float ggx0 = (ag2 * ag2) / max(1e-5, denom0 * denom0);
    float ag2_fill = min(0.65, ag2 * 1.65);
    float denom1 = ndh1 * ndh1 * (ag2_fill - 1.0) + 1.0;
    float ggx1 = (ag2_fill * ag2_fill) / max(1e-5, denom1 * denom1);
    float gloss_norm = mix(0.54, 1.0, clamp(($u_shininess - 8.0) / 56.0, 0.0, 1.0));
    float horizon0 = smoothstep(0.0, 0.22, d0);
    float horizon1 = smoothstep(0.0, 0.22, d1 + 1e-4) * clamp($u_fill_ratio * 2.5, 0.0, 1.0);
    float spec = (ggx0 * 0.88 * horizon0 + ggx1 * 0.20 * horizon1) * gloss_norm * $u_spec_scale * $u_spec_gain;
    if (is_back) {
        spec *= ($u_clip_enabled > 0.5 ? 0.34 : 0.18);
    }

    vec3 base_col = clamp($u_base_color.rgb * clamp(v_ao, 0.0, 1.0), 0.0, 1.0);
    float amb_eff = $u_ambient * $u_ambient_scale;
    float diff = clamp(amb_eff * (0.76 + 0.36 * sky) + $u_diffuse * (0.78 * d0 + 0.78 * d1 + 0.85 * d2), 0.08, 1.15);
    if (is_back) {
        diff *= ($u_clip_enabled > 0.5 ? 0.80 : 0.88);
    }
    float edge = smoothstep(max(0.01, 1.0 - $u_outline_width), 1.0, 1.0 - nz);
    vec3 rim_col = base_col * mix(vec3(0.42), base_col * 0.72, 0.65);
    vec3 lit = mix(base_col * diff, rim_col * max(0.35, diff), $u_outline * edge);

    float tm = clamp($u_transmode, 0.0, 1.0);
    float fres = pow(1.0 - nz, $u_fresnel_power);
    lit = mix(lit, vec3(1.0), tm * $u_rim_bright * fres);

    if ($u_depth_cue > 0.001) {
        float fog_t = clamp((0.65 * $u_scene_radius - v_view_z) / max(0.5, 1.85 * $u_scene_radius), 0.0, 1.0);
        float fog = smoothstep(0.0, 1.0, fog_t) * clamp($u_depth_cue, 0.0, 1.0);
        lit = mix(lit, $u_background, 0.76 * fog);
        spec *= (1.0 - 0.65 * fog);
    }

    vec3 lit_c = clamp(lit, 0.0, 1.0);
    float r_spec = clamp(spec, 0.0, 1.0);

    if ($u_opacity >= 0.995) {
        vec3 col = mix(lit_c, vec3(1.0), r_spec);
        gl_FragColor = vec4(col, 1.0);
    } else {
        float a_uni = clamp($u_opacity + $u_outline * edge * 0.08 * (1.0 - $u_opacity), 0.02, 1.0);
        float eff_base = mix($u_base_alpha, 1.0, pow($u_opacity, 3.0));
        float rim_scale = min(1.0, $u_opacity * 1.35);
        float a_fres = clamp($u_opacity * eff_base + (1.0 - eff_base) * $u_fresnel_gain * fres * rim_scale, 0.02, 1.0);
        float a = mix(a_uni, a_fres, tm);
        if ($u_pass_mode < -0.5) {
            a *= ($u_clip_enabled > 0.5 ? 0.76 : 0.30);
        }
        float out_a = clamp(a + r_spec * (1.0 - a), 0.0, 1.0);
        vec3 premul_rgb = vec3(r_spec) + (1.0 - r_spec) * lit_c * a;
        gl_FragColor = vec4(clamp(premul_rgb, 0.0, out_a), out_a);
        if ($u_accumulate > 0.5) {
            // Summed optical thickness gives product transmittance. The
            // color average is approximate, independent of phase order.
            float tau = -log(max(1.0 - out_a, 0.0001));
            gl_FragColor = vec4(gl_FragColor.rgb * (tau / max(0.0001, out_a)), tau);
        }
    }
}
"""


_INDEXED_ORBITAL_DEPTH_VERT = """
varying float v_view_z;

void main() {
    vec4 pos_local = vec4($a_position, 1.0);
    gl_Position = $transform(pos_local);

    vec4 pos_scene = $visual2scene(pos_local);
    pos_scene /= pos_scene.w;
    vec4 origin_scene = $visual2scene(vec4(0.0, 0.0, 0.0, 1.0));
    origin_scene /= origin_scene.w;
    vec4 o_doc = $scene2doc(origin_scene);
    o_doc /= o_doc.w;

    vec4 p_c = $doc2scene(o_doc);
    vec4 p_r = $doc2scene(o_doc + vec4(1.0, 0.0, 0.0, 0.0));
    vec4 p_u = $doc2scene(o_doc + vec4(0.0, -1.0, 0.0, 0.0));
    vec3 c3 = p_c.xyz / p_c.w;
    vec3 cam_right = normalize(p_r.xyz / p_r.w - c3);
    vec3 cam_up = normalize(p_u.xyz / p_u.w - c3);
    vec3 cam_front = normalize(cross(cam_right, cam_up));

    v_view_z = dot(pos_scene.xyz - $u_scene_center, cam_front);
}
"""

_INDEXED_ORBITAL_DEPTH_FRAG = """
varying float v_view_z;

void main() {
    if ($u_opacity <= 0.001) {
        discard;
    }
    if ($u_clip_enabled > 0.5 && v_view_z > $u_clip_z) {
        discard;
    }
    if (!gl_FrontFacing) {
        discard;
    }
    gl_FragColor = vec4(0.0);
}
"""


class _IndexedOrbitalDepthPassVisual(Visual):
    """共享 (vbo_pos, ibo_faces) 的零色彩掩码前景深度预通 Visual（order=4）。

    在正负两相半透明着色之前统一将最近可见前表面深度写入硬件深度缓冲（保留颜色缓冲中的分子骨架），
    从根源上杜绝后方蓝瓣跨越无原子空白区覆盖前方红瓣（或反之）以及凹面叶瓣自叠暗斑。
    """

    def __init__(self, vbo_pos: VertexBuffer, ibo_faces: IndexBuffer, *, owner):
        self._owner = owner
        super().__init__(vcode=_INDEXED_ORBITAL_DEPTH_VERT, fcode=_INDEXED_ORBITAL_DEPTH_FRAG)
        self._draw_mode = "triangles"
        self._index_buffer = ibo_faces
        self.shared_program.vert["a_position"] = vbo_pos
        self.freeze()

    def _prepare_transforms(self, view):
        tr = view.transforms
        vp = view.view_program.vert
        vp["transform"] = tr.get_transform()
        vp["visual2scene"] = tr.get_transform("visual", "scene")
        vp["scene2doc"] = tr.get_transform("scene", "document")
        vp["doc2scene"] = tr.get_transform("document", "scene")

    def _prepare_draw(self, view):
        ow = self._owner
        return bool(ow._phase_active and ow._has_geometry and ow._opacity < 0.995 and not ow._oit_stage)


_IndexedOrbitalDepthNode = create_visual_node(_IndexedOrbitalDepthPassVisual)


class _IndexedOrbitalPassVisual(Visual):
    """绑定共享 (vbo_pos, vbo_norm, vbo_ao, ibo_faces) 的单遍索引化轨道渲染子 Visual。"""

    def __init__(self, vbo_pos: VertexBuffer, vbo_norm: VertexBuffer,
                 vbo_ao: VertexBuffer, ibo_faces: IndexBuffer, *,
                 pass_mode: float, owner):
        self._owner = owner
        self._pass_mode = float(pass_mode)
        super().__init__(vcode=_INDEXED_ORBITAL_VERT, fcode=_INDEXED_ORBITAL_FRAG)
        self._draw_mode = "triangles"
        self._index_buffer = ibo_faces
        self.shared_program.vert["a_position"] = vbo_pos
        self.shared_program.vert["a_normal"] = vbo_norm
        self.shared_program.vert["a_ao"] = vbo_ao
        self.freeze()

    def _prepare_transforms(self, view):
        tr = view.transforms
        vp = view.view_program.vert
        vp["transform"] = tr.get_transform()
        vp["visual2scene"] = tr.get_transform("visual", "scene")
        vp["scene2doc"] = tr.get_transform("scene", "document")
        vp["doc2scene"] = tr.get_transform("document", "scene")

    def _prepare_draw(self, view):
        owner = self._owner
        if owner._oit_stage == 1 or not (owner._phase_active and owner._has_geometry):
            return False
        self.shared_program.frag["u_accumulate"] = float(owner._oit_stage == 2)
        return True

    def _configure_gl_state(self):
        if self._owner._oit_stage == 2:
            from vispy import gloo
            gloo.set_state("translucent", depth_test=True, depth_func="less", depth_mask=False,
                           cull_face="back", blend_func=("one", "one"),
                           color_mask=(True, True, True, True))
        else:
            super()._configure_gl_state()


class _IndexedOrbitalCompoundVisual(CompoundVisual):
    """共享单套索引化顶点/法线/AO/面缓冲的双遍半透明持久轨道槽位（0 次 GLSL 重编译，9.2× 带宽缩减）。"""

    def __init__(
        self,
        *,
        base_color: tuple[float, float, float, float] = (0.85, 0.18, 0.22, 1.0),
        opacity: float = 0.90,
        style: str = "vmd_semi_rb",
        order: int = 5,
    ):
        self._vbo_pos = VertexBuffer(np.zeros((1, 3), dtype=np.float32))
        self._vbo_norm = VertexBuffer(np.array([[0.0, 0.0, 1.0]], dtype=np.float32))
        self._vbo_ao = VertexBuffer(np.ones((1,), dtype=np.float32))
        self._ibo_faces = IndexBuffer(np.zeros((3,), dtype=np.uint32))

        self._oit_stage = 0
        self._n_verts = 0
        self._has_geometry = False
        self._phase_active = False
        self._bounds_min = np.zeros(3, dtype=np.float32)
        self._bounds_max = np.zeros(3, dtype=np.float32)

        c4 = tuple(float(c) for c in base_color[:4]) if len(base_color) >= 4 else (*tuple(float(c) for c in base_color[:3]), 1.0)
        self._base_color = c4
        self._opacity = float(np.clip(opacity, 0.05, 1.0))
        self._style = style if style in SURFACE_STYLE_PRESETS else "vmd_semi_rb"
        cfg = SURFACE_STYLE_PRESETS[self._style]
        self._transmode = float(cfg["transmode"])
        self._ambient = float(cfg["ambient"])
        self._diffuse = float(cfg["diffuse"])
        self._spec_scale = float(cfg["spec_scale"])
        self._shininess = float(cfg["shininess"])
        self._outline = float(cfg["outline"])
        self._outline_width = float(cfg["outline_width"])
        self._base_alpha = float(cfg["base_alpha"])
        self._fresnel_gain = float(cfg["fresnel_gain"])
        self._fresnel_power = float(cfg["fresnel_power"])
        self._rim_bright = float(cfg["rim_bright"])

        self._override_shininess: float | None = None
        self._override_transmode: float | None = None
        self._override_outline: float | None = None

        k_dir, f_dir, r_dir = resolve_studio_light_vectors((-0.36, 0.42))
        self._light_key = k_dir
        self._light_fill = f_dir
        self._light_rim = r_dir
        self._ambient_scale = 1.0
        self._spec_gain = 1.0
        self._fill_ratio = 0.30
        self._rim_ratio = 0.16
        self._depth_cue = 0.0
        self._scene_center = (0.0, 0.0, 0.0)
        self._scene_radius = 4.0
        self._background = (1.0, 1.0, 1.0)
        self._clip_enabled = 0.0
        self._clip_z = 0.0
        self._base_order = max(5, int(order))

        self._depth_pass = _IndexedOrbitalDepthNode(
            self._vbo_pos, self._ibo_faces, owner=self,
        )
        self._back_pass = _IndexedOrbitalPassVisual(
            self._vbo_pos, self._vbo_norm, self._vbo_ao, self._ibo_faces,
            pass_mode=-1.0, owner=self,
        )
        self._front_pass = _IndexedOrbitalPassVisual(
            self._vbo_pos, self._vbo_norm, self._vbo_ao, self._ibo_faces,
            pass_mode=+1.0, owner=self,
        )
        self._sync_all_uniforms()
        super().__init__([self._front_pass, self._back_pass])
        self.unfreeze()
        self._apply_gl_state(order=self._base_order)
        self.freeze()

    @property
    def is_phase_active(self) -> bool:
        return bool(self._phase_active and self._has_geometry)

    def _effective_shininess(self) -> float:
        return float(self._override_shininess if self._override_shininess is not None else self._shininess)

    def _effective_transmode(self) -> float:
        return float(self._override_transmode if self._override_transmode is not None else self._transmode)

    def _effective_outline(self) -> float:
        return float(self._override_outline if self._override_outline is not None else self._outline)

    def _write_pass_uniforms(self, pvis: _IndexedOrbitalPassVisual) -> None:
        vp = pvis.shared_program.vert
        fp = pvis.shared_program.frag
        vp["u_scene_center"] = self._scene_center
        fp["u_base_color"] = self._base_color
        fp["u_opacity"] = self._opacity
        fp["u_accumulate"] = 0.
        fp["u_transmode"] = self._effective_transmode()
        fp["u_ambient"] = self._ambient
        fp["u_diffuse"] = self._diffuse
        fp["u_spec_scale"] = self._spec_scale
        fp["u_shininess"] = self._effective_shininess()
        fp["u_outline"] = self._effective_outline()
        fp["u_outline_width"] = self._outline_width
        fp["u_base_alpha"] = self._base_alpha
        fp["u_fresnel_gain"] = self._fresnel_gain
        fp["u_fresnel_power"] = self._fresnel_power
        fp["u_rim_bright"] = self._rim_bright
        fp["u_light_key"] = self._light_key
        fp["u_light_fill"] = self._light_fill
        fp["u_light_rim"] = self._light_rim
        fp["u_ambient_scale"] = self._ambient_scale
        fp["u_spec_gain"] = self._spec_gain
        fp["u_fill_ratio"] = self._fill_ratio
        fp["u_rim_ratio"] = self._rim_ratio
        fp["u_depth_cue"] = self._depth_cue
        fp["u_scene_radius"] = self._scene_radius
        fp["u_background"] = self._background
        fp["u_clip_enabled"] = self._clip_enabled
        fp["u_clip_z"] = self._clip_z
        fp["u_pass_mode"] = pvis._pass_mode

    def _write_depth_uniforms(self) -> None:
        dp = getattr(self, "_depth_pass", None)
        if dp is None:
            return
        dp.shared_program.vert["u_scene_center"] = self._scene_center
        dp.shared_program.frag["u_opacity"] = self._opacity
        dp.shared_program.frag["u_clip_enabled"] = self._clip_enabled
        dp.shared_program.frag["u_clip_z"] = self._clip_z

    def _sync_all_uniforms(self) -> None:
        self._write_depth_uniforms()
        self._write_pass_uniforms(self._back_pass)
        self._write_pass_uniforms(self._front_pass)

    def _set_uniform_both(self, stage: str, name: str, value) -> None:
        for pv in (self._back_pass, self._front_pass):
            prog = pv.shared_program.vert if stage == "vert" else pv.shared_program.frag
            prog[name] = value
        dp = getattr(self, "_depth_pass", None)
        if dp is not None:
            if stage == "vert" and name == "u_scene_center":
                dp.shared_program.vert[name] = value
            elif stage == "frag" and name in ("u_opacity", "u_clip_enabled", "u_clip_z"):
                dp.shared_program.frag[name] = value

    def _apply_gl_state(self, *, order: int = 5) -> None:
        base_order = max(5, int(order))
        self._base_order = base_order
        if hasattr(self, "order"):
            self.order = base_order
        dp = getattr(self, "_depth_pass", None)
        # Invariant #4: inactive/empty phase slot must NEVER wake Depth, Back, or Front Pass
        if not (self._phase_active and self._has_geometry):
            if dp is not None:
                dp.visible = False
            self._back_pass.visible = False
            self._front_pass.visible = False
            self.visible = False
            _invalidate_canvas_draw_order(self)
            if dp is not None:
                _invalidate_canvas_draw_order(dp)
            return

        self.visible = True
        premul_blend = ("one", "one_minus_src_alpha", "one", "one_minus_src_alpha")
        if self._opacity >= 0.995:
            if dp is not None:
                dp.visible = False
            self._back_pass.visible = False
            self._front_pass.set_gl_state(
                "opaque", depth_test=True, depth_func="less",
                depth_mask=True, cull_face=False,
                color_mask=(True, True, True, True),
            )
            self._front_pass.visible = True
        else:
            if dp is not None:
                dp.set_gl_state(
                    "opaque", depth_test=True, depth_func="less",
                    depth_mask=True, cull_face="back",
                    color_mask=(False, False, False, False),
                )
                dp.order = 4
                dp.visible = True
            self._front_pass.set_gl_state(
                "translucent", depth_test=True, depth_func="lequal",
                depth_mask=False, cull_face="back",
                blend_func=premul_blend,
                color_mask=(True, True, True, True),
            )
            self._front_pass.visible = True
            if self._clip_enabled > 0.5:
                self._back_pass.set_gl_state(
                    "translucent", depth_test=True, depth_func="less",
                    depth_mask=True, cull_face="front",
                    blend_func=premul_blend,
                    color_mask=(True, True, True, True),
                )
                self._back_pass.visible = True
            else:
                self._back_pass.visible = False
        _invalidate_canvas_draw_order(self)
        if dp is not None:
            _invalidate_canvas_draw_order(dp)

    def set_phase_visible(self, active: bool) -> None:
        """切换该相位槽位显隐；当 active=False 时同时强制关闭前后双遍渲染。"""
        self._phase_active = bool(active) and self._has_geometry
        self._apply_gl_state(order=self._base_order)
        self.update()

    def hibernate_buffers(self) -> None:
        """后台非活动标签页显存休眠：将 GPU 缓冲收缩为退化空缓冲，切回时无损恢复。"""
        self._phase_active = False
        self._has_geometry = False
        self._n_verts = 0
        self._vbo_pos.set_data(np.zeros((1, 3), dtype=np.float32), convert=False)
        self._vbo_norm.set_data(np.array([[0.0, 0.0, 1.0]], dtype=np.float32), convert=False)
        self._vbo_ao.set_data(np.ones((1,), dtype=np.float32), convert=False)
        self._ibo_faces.set_data(np.zeros((3,), dtype=np.uint32), convert=False)
        self._apply_gl_state(order=self._base_order)

    def set_surface_data(
        self,
        vertices: np.ndarray,
        vert_normals: np.ndarray | None,
        faces: np.ndarray,
        ao_factors: np.ndarray | None = None,
        *,
        base_color: tuple[float, float, float, float] | None = None,
        style: str | None = None,
        opacity: float | None = None,
    ) -> None:
        """原地上传紧凑索引化顶点/法线/AO/三角面缓冲（单套 VBO/IBO 双遍共享，零 GLSL 重编译）。"""
        if vertices is None or faces is None or len(vertices) == 0 or len(faces) == 0:
            self._has_geometry = False
            self._n_verts = 0
            self.set_phase_visible(False)
            return

        v = np.ascontiguousarray(vertices, dtype=np.float32)
        f = np.ascontiguousarray(faces, dtype=np.uint32)
        nv = len(v)
        if vert_normals is not None and len(vert_normals) == nv:
            vn = np.ascontiguousarray(vert_normals, dtype=np.float32)
        else:
            vn = np.ascontiguousarray(_vertex_normals_from_mesh(v, f, None), dtype=np.float32)
        if ao_factors is not None and len(ao_factors) == nv:
            ao = np.ascontiguousarray(ao_factors, dtype=np.float32)
        else:
            ao = np.ones(nv, dtype=np.float32)

        self._vbo_pos.set_data(v, convert=False)
        self._vbo_norm.set_data(vn, convert=False)
        self._vbo_ao.set_data(ao, convert=False)
        self._ibo_faces.set_data(f, convert=False)
        self._n_verts = nv
        self._bounds_min = v.min(axis=0)
        self._bounds_max = v.max(axis=0)
        self._has_geometry = True

        if base_color is not None:
            c4 = (
                tuple(float(c) for c in base_color[:4])
                if len(base_color) >= 4
                else (*tuple(float(c) for c in base_color[:3]), 1.0)
            )
            self._base_color = c4
            self._set_uniform_both("frag", "u_base_color", self._base_color)
        if style is not None and style in SURFACE_STYLE_PRESETS and style != self._style:
            self.set_style(style, clear_overrides=False)
        if opacity is not None:
            self._opacity = float(np.clip(opacity, 0.05, 1.0))
            self._set_uniform_both("frag", "u_opacity", self._opacity)

        self._phase_active = True
        self._apply_gl_state(order=self._base_order)
        self.update()

    def set_base_color(self, color: tuple[float, float, float, float]) -> None:
        c4 = (
            tuple(float(c) for c in color[:4])
            if len(color) >= 4
            else (*tuple(float(c) for c in color[:3]), 1.0)
        )
        self._base_color = c4
        self._set_uniform_both("frag", "u_base_color", self._base_color)
        self.update()

    def set_ao_factors(self, ao_factors: np.ndarray | None) -> None:
        if not self._has_geometry or self._n_verts <= 0:
            return
        if ao_factors is not None and len(ao_factors) == self._n_verts:
            ao = np.ascontiguousarray(ao_factors, dtype=np.float32)
        else:
            ao = np.ones(self._n_verts, dtype=np.float32)
        self._vbo_ao.set_data(ao, convert=False)
        self.update()

    def set_style(self, style: str, *, clear_overrides: bool = True) -> None:
        key = style if style in SURFACE_STYLE_PRESETS else "vmd_semi_rb"
        cfg = SURFACE_STYLE_PRESETS[key]
        self._style = key
        self._transmode = float(cfg["transmode"])
        self._ambient = float(cfg["ambient"])
        self._diffuse = float(cfg["diffuse"])
        self._spec_scale = float(cfg["spec_scale"])
        self._shininess = float(cfg["shininess"])
        self._outline = float(cfg["outline"])
        self._outline_width = float(cfg["outline_width"])
        self._base_alpha = float(cfg["base_alpha"])
        self._fresnel_gain = float(cfg["fresnel_gain"])
        self._fresnel_power = float(cfg["fresnel_power"])
        self._rim_bright = float(cfg["rim_bright"])
        if clear_overrides:
            self._override_shininess = None
            self._override_transmode = None
            self._override_outline = None
        self._sync_all_uniforms()
        self.update()

    def set_material_overrides(
        self,
        *,
        shininess: float | None = None,
        transmode: float | None = None,
        outline: float | None = None,
    ) -> None:
        self._override_shininess = None if shininess is None else float(np.clip(shininess, 4.0, 160.0))
        self._override_transmode = None if transmode is None else float(np.clip(transmode, 0.0, 1.0))
        self._override_outline = None if outline is None else float(np.clip(outline, 0.0, 1.0))
        self._set_uniform_both("frag", "u_shininess", self._effective_shininess())
        self._set_uniform_both("frag", "u_transmode", self._effective_transmode())
        self._set_uniform_both("frag", "u_outline", self._effective_outline())
        self.update()

    def set_light_rig(
        self,
        *,
        key_xy: tuple[float, float] = (-0.36, 0.42),
        ambient_scale: float = 1.0,
        spec_gain: float = 1.0,
        fill_ratio: float = 0.30,
        rim_ratio: float = 0.16,
    ) -> None:
        k_dir, f_dir, r_dir = resolve_studio_light_vectors(key_xy)
        self._light_key = k_dir
        self._light_fill = f_dir
        self._light_rim = r_dir
        self._ambient_scale = float(np.clip(ambient_scale, 0.0, 2.0))
        self._spec_gain = float(np.clip(spec_gain, 0.0, 2.0))
        self._fill_ratio = float(np.clip(fill_ratio, 0.0, 1.0))
        self._rim_ratio = float(np.clip(rim_ratio, 0.0, 1.0))
        self._set_uniform_both("frag", "u_light_key", self._light_key)
        self._set_uniform_both("frag", "u_light_fill", self._light_fill)
        self._set_uniform_both("frag", "u_light_rim", self._light_rim)
        self._set_uniform_both("frag", "u_ambient_scale", self._ambient_scale)
        self._set_uniform_both("frag", "u_spec_gain", self._spec_gain)
        self._set_uniform_both("frag", "u_fill_ratio", self._fill_ratio)
        self._set_uniform_both("frag", "u_rim_ratio", self._rim_ratio)
        self.update()

    def set_scene_bounds(
        self,
        center: tuple[float, float, float],
        radius: float,
        *,
        background: tuple[float, float, float] | None = None,
    ) -> None:
        self._scene_center = tuple(float(c) for c in center[:3])
        self._scene_radius = max(1.0, float(radius))
        self._set_uniform_both("vert", "u_scene_center", self._scene_center)
        self._set_uniform_both("frag", "u_scene_radius", self._scene_radius)
        if background is not None:
            self._background = tuple(float(c) for c in background[:3])
            self._set_uniform_both("frag", "u_background", self._background)

    def set_depth_cue(
        self,
        strength: float,
        *,
        center: tuple[float, float, float] | None = None,
        radius: float | None = None,
        background: tuple[float, float, float] | None = None,
    ) -> None:
        self._depth_cue = float(np.clip(strength, 0.0, 1.0))
        self._set_uniform_both("frag", "u_depth_cue", self._depth_cue)
        if center is not None or radius is not None or background is not None:
            self.set_scene_bounds(
                center if center is not None else self._scene_center,
                radius if radius is not None else self._scene_radius,
                background=background,
            )

    def set_clip_plane(
        self,
        enabled: bool,
        clip_z: float = 0.0,
        *,
        center: tuple[float, float, float] | None = None,
        radius: float | None = None,
    ) -> None:
        self._clip_enabled = 1.0 if enabled else 0.0
        self._clip_z = float(clip_z)
        self._set_uniform_both("frag", "u_clip_enabled", self._clip_enabled)
        self._set_uniform_both("frag", "u_clip_z", self._clip_z)
        if center is not None or radius is not None:
            self.set_scene_bounds(
                center if center is not None else self._scene_center,
                radius if radius is not None else self._scene_radius,
            )
        self._apply_gl_state(order=self._base_order)

    def set_base_order(self, order: int) -> None:
        base = max(5, int(order))
        if base == self._base_order and getattr(self, "order", base) == base:
            return
        self._apply_gl_state(order=base)

    def set_opacity(self, opacity: float) -> None:
        self._opacity = float(np.clip(opacity, 0.05, 1.0))
        self._set_uniform_both("frag", "u_opacity", self._opacity)
        self._apply_gl_state(order=self._base_order)
        self.update()

    def _compute_bounds(self, axis, view):
        if not (self._phase_active and self._has_geometry):
            return None
        return (float(self._bounds_min[axis]), float(self._bounds_max[axis]))


_IndexedOrbitalVisualBase = create_visual_node(_IndexedOrbitalCompoundVisual)


class IndexedOrbitalVisual(_IndexedOrbitalVisualBase):
    """带自动父节点联动深度预通子节点的索引化双遍持久轨道 Visual。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.events.parent_change.connect(self._on_owner_parent_change)
        if self.parent is not None:
            self._sync_depth_parent()

    def _sync_depth_parent(self) -> None:
        dp = getattr(self, "_depth_pass", None)
        if dp is None:
            return
        target_parent = self.parent
        if dp.parent is not target_parent:
            dp.parent = target_parent
        dp.order = 4
        _invalidate_canvas_draw_order(dp)

    def _on_owner_parent_change(self, event=None) -> None:  # noqa: ARG002
        self._sync_depth_parent()


def extract_wireframe_edges(
    vertices: np.ndarray,
    faces: np.ndarray,
    colors: np.ndarray | None = None,
    *,
    max_segments: int = 28_000,
) -> tuple[np.ndarray, np.ndarray | None]:
    """从三角网格提取去重并均匀抽稀的线框线段顶点与颜色（适配 E7 ESP/MO Wireframe 模式）。"""
    verts = np.asarray(vertices, dtype=np.float32)
    f = np.asarray(faces, dtype=np.int64)
    if len(verts) == 0 or len(f) == 0:
        return np.zeros((0, 3), dtype=np.float32), (None if colors is None else np.zeros((0, 4), dtype=np.float32))
    e01 = f[:, [0, 1]]
    e12 = f[:, [1, 2]]
    e20 = f[:, [2, 0]]
    edges = np.vstack([e01, e12, e20])
    edges.sort(axis=1)
    # 64-bit 键向量化去重
    keys = edges[:, 0] * (len(verts) + 1) + edges[:, 1]
    _, uniq_idx = np.unique(keys, return_index=True)
    uniq_edges = edges[uniq_idx]
    if len(uniq_edges) > max_segments:
        stride = max(1, int(np.ceil(len(uniq_edges) / max_segments)))
        uniq_edges = uniq_edges[::stride]
    flat_idx = uniq_edges.ravel()
    seg_pos = verts[flat_idx]
    if colors is None:
        return seg_pos, None
    c_arr = np.asarray(colors, dtype=np.float32)
    if c_arr.ndim == 2 and c_arr.shape[1] == 3:
        alpha = np.ones((len(c_arr), 1), dtype=np.float32)
        c_arr = np.hstack([c_arr, alpha])
    return seg_pos, c_arr[flat_idx]


def compute_surface_ao(
    vertices: np.ndarray,
    normals: np.ndarray,
    atom_coords: np.ndarray,
    atom_radii: np.ndarray,
    *,
    strength: float = 0.34,
) -> np.ndarray:
    """纯 NumPy 解析球体环境遮蔽因子（返回每顶点 [1-strength, 1.0] 亮度系数，~15 ms）。"""
    v = np.asarray(vertices, dtype=np.float32)
    n = np.asarray(normals, dtype=np.float32)
    c = np.asarray(atom_coords, dtype=np.float32)
    r = np.asarray(atom_radii, dtype=np.float32)
    if len(v) == 0 or len(c) == 0 or strength <= 0.0:
        return np.ones(len(v), dtype=np.float32)
    # 若 normals 是按面展开 (3F, 3) 而 vertices 是 (V, 3)，安全回退为无遮蔽
    if len(n) != len(v):
        return np.ones(len(v), dtype=np.float32)
    occ = np.zeros(len(v), dtype=np.float32)
    r2 = (r * 0.92) ** 2
    batch = 4096
    for i0 in range(0, len(v), batch):
        i1 = min(len(v), i0 + batch)
        vb = v[i0:i1]
        nb = n[i0:i1]
        diff = c[None, :, :] - vb[:, None, :]  # (B, A, 3)
        dist2 = np.einsum("ijk,ijk->ij", diff, diff) + np.float32(1e-4)
        inv_d = 1.0 / np.sqrt(dist2)
        cos_t = np.einsum("ijk,ik->ij", diff, nb) * inv_d
        # 仅统计位于法线半球前方（cos_t > 0）的原子立体角遮蔽
        solid = np.maximum(0.0, cos_t) * np.minimum(1.0, r2[None, :] / dist2)
        occ[i0:i1] = np.clip(solid.sum(axis=1) * np.float32(0.45), 0.0, 1.0)
    return (1.0 - np.float32(strength) * occ).astype(np.float32)


def _vertex_normals_from_mesh(vertices: np.ndarray, faces: np.ndarray,
                              face_normals: np.ndarray | None = None) -> np.ndarray:
    """将按面展开的法线或三角面法线快速汇总为单位顶点法线 (V, 3)。"""
    v = np.asarray(vertices, dtype=np.float32)
    f = np.asarray(faces, dtype=np.int64)
    vn = np.zeros((len(v), 3), dtype=np.float32)
    if len(v) == 0 or len(f) == 0:
        return vn
    if face_normals is not None and len(face_normals) == len(f) * 3:
        fn = np.asarray(face_normals, dtype=np.float32).reshape(len(f), 3, 3)
        np.add.at(vn, f[:, 0], fn[:, 0])
        np.add.at(vn, f[:, 1], fn[:, 1])
        np.add.at(vn, f[:, 2], fn[:, 2])
    else:
        tri = v[f]
        cr = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        np.add.at(vn, f[:, 0], cr)
        np.add.at(vn, f[:, 1], cr)
        np.add.at(vn, f[:, 2], cr)
    nrm = np.linalg.norm(vn, axis=1, keepdims=True)
    return vn / np.maximum(nrm, np.float32(1e-6))


def compute_orbital_ao(
    surfaces: list,
    atom_coords: np.ndarray | None = None,
    atom_radii: np.ndarray | None = None,
    *,
    bond_pairs: list[tuple[int, int]] | None = None,
    bond_radius: float = 0.14,
    strength: float = 0.36,
    max_lobe_samples: int = 128,
) -> list[np.ndarray]:
    """Tachyon 级轨道多叶瓣 + 分子球棍（含化学键胶囊体）解析环境遮蔽（纯 NumPy ~15 ms）。

    采用内缩代理球（occluder = v - 1.15·r·n）+ 原子核球 + 化学键线段胶囊采样构造遮挡源：
    - 光滑凸瓣外表面所有代理球均位于切平面后方（cos θ ≤ 0），零伪暗斑；
    - 正负瓣交界缝隙、化学键穿出轨道根部与凹谷精准叠加柔和立体接触阴影。
    """
    if not surfaces or strength <= 0.0:
        return [np.ones(len(getattr(s, "vertices", ())), dtype=np.float32) for s in (surfaces or ())]

    v_list: list[np.ndarray] = []
    vn_list: list[np.ndarray] = []
    total_verts = 0
    for s in surfaces:
        verts = np.asarray(s.vertices, dtype=np.float32)
        faces = np.asarray(s.faces, dtype=np.int64)
        vn_pre = getattr(s, "vert_normals", None)
        if vn_pre is not None and len(vn_pre) == len(verts):
            vn = np.asarray(vn_pre, dtype=np.float32)
        else:
            vn = _vertex_normals_from_mesh(verts, faces, getattr(s, "normals", None))
        v_list.append(verts)
        vn_list.append(vn)
        total_verts += len(verts)

    if total_verts == 0:
        return [np.ones(len(v), dtype=np.float32) for v in v_list]

    # 收集跨所有叶瓣的均匀抽样内缩遮挡球
    occ_centers: list[np.ndarray] = []
    occ_r2: list[np.ndarray] = []

    if atom_coords is not None and len(atom_coords) > 0:
        ac = np.asarray(atom_coords, dtype=np.float32)
        ar = (np.asarray(atom_radii, dtype=np.float32)
              if atom_radii is not None and len(atom_radii) == len(ac)
              else np.full(len(ac), 0.75, dtype=np.float32))
        occ_centers.append(ac)
        occ_r2.append((ar * np.float32(0.88)) ** 2)

        if bond_pairs:
            valid_pairs = [
                (int(i), int(j)) for (i, j) in bond_pairs
                if 0 <= int(i) < len(ac) and 0 <= int(j) < len(ac) and int(i) != int(j)
            ]
            if valid_pairs:
                pi = ac[[p[0] for p in valid_pairs]]
                pj = ac[[p[1] for p in valid_pairs]]
                d_ij = pj - pi
                caps = np.vstack([
                    pi + np.float32(0.26) * d_ij,
                    pi + np.float32(0.50) * d_ij,
                    pi + np.float32(0.74) * d_ij,
                ])
                r_cap = np.float32(max(0.18, float(bond_radius) * 1.55))
                occ_centers.append(caps)
                occ_r2.append(np.full(len(caps), r_cap * r_cap, dtype=np.float32))

    all_v = np.vstack([v for v in v_list if len(v)])
    all_n = np.vstack([vn for vn in vn_list if len(vn)])
    span = float(np.linalg.norm(all_v.max(axis=0) - all_v.min(axis=0)))
    stride = max(1, len(all_v) // max(16, int(max_lobe_samples)))
    sv = all_v[::stride]
    sn = all_n[::stride]
    r_proxy = np.float32(np.clip(span / max(10.0, float(np.sqrt(len(sv))) * 2.2), 0.24, 0.72))
    # 内缩 1.18 倍半径，严格保证同一凸面不自遮挡，只对凹谷与相对叶瓣投射柔和阴影
    inset_centers = sv - sn * (r_proxy * np.float32(1.18))
    occ_centers.append(inset_centers)
    occ_r2.append(np.full(len(inset_centers), r_proxy * r_proxy, dtype=np.float32))

    C = np.vstack(occ_centers).astype(np.float32, copy=False)   # (M, 3)
    R2 = np.concatenate(occ_r2).astype(np.float32, copy=False)  # (M,)

    out_ao: list[np.ndarray] = []
    batch = 4096
    st = np.float32(np.clip(strength, 0.0, 0.75))
    try:
        from vendor.orcaview.iso_native import compute_orbital_ao_native
    except Exception:  # noqa: BLE001
        compute_orbital_ao_native = None
    for verts, vn in zip(v_list, vn_list):
        nv = len(verts)
        if nv == 0:
            out_ao.append(np.ones(0, dtype=np.float32))
            continue
        if compute_orbital_ao_native is not None:
            native_ao = compute_orbital_ao_native(verts, vn, C, R2, float(st))
            if native_ao is not None:
                out_ao.append(native_ao)
                continue
        occ = np.zeros(nv, dtype=np.float32)
        for i0 in range(0, nv, batch):
            i1 = min(nv, i0 + batch)
            vb = verts[i0:i1]
            nb = vn[i0:i1]
            diff = C[None, :, :] - vb[:, None, :]
            dist2 = np.einsum("ijk,ijk->ij", diff, diff) + np.float32(0.06)
            inv_d = 1.0 / np.sqrt(dist2)
            cos_t = np.einsum("ijk,ik->ij", diff, nb) * inv_d
            # 立体角近似：1 - sqrt(1 - r^2/d^2) ≈ 0.5 * r^2/d^2，按余弦加权
            solid = np.maximum(np.float32(0.0), cos_t) * np.minimum(np.float32(0.85), R2[None, :] / dist2)
            occ[i0:i1] = np.clip(solid.sum(axis=1) * np.float32(0.28), 0.0, 1.0)
        out_ao.append((np.float32(1.0) - st * occ).astype(np.float32))
    return out_ao


# ---------------------------------------------------------------- 兼容旧 API

def headlight_dir(camera):
    return (0.0, 0.0, 1.0)


def set_headlight(mesh, camera, ambient=0.45, diffuse=0.55, specular=0.55,
                  shininess=50.0):
    spec_scale = 0.65 if specular <= 0.5 else 1.0
    return apply_matcap(mesh, camera, spec_scale=spec_scale)


def refresh_headlight(mesh, camera):
    # MatCap 在着色器中实时基于视图基计算，相机变化无需 Python 侧更新
    pass


def set_view_light(mesh, camera, ambient=0.45, diffuse=0.55, specular=0.55,
                   shininess=50.0):
    spec_scale = 0.65 if specular <= 0.5 else 1.0
    return apply_matcap(mesh, camera, spec_scale=spec_scale)


def refresh_view_light(mesh, camera):
    pass


def apply_light(mesh, camera=None, ambient=0.45, diffuse=0.55, specular=0.55,
                fill=0.0, shininess=50.0):
    spec_scale = 0.65 if specular <= 0.5 else 1.0
    return apply_matcap(mesh, camera, spec_scale=spec_scale)
