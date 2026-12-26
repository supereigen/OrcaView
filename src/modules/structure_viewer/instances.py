"""Template instancing for opaque ball-and-stick models on Qt desktop GL."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes as ct
import os

import numpy as np
from PySide6.QtGui import QOpenGLContext
from vispy import gloo
from vispy.gloo import gl
from vispy.scene.visuals import create_visual_node
from vispy.visuals import Visual
from vispy.visuals.shaders import Varying

from vendor.orcaview.camera import screen_axes_world

from .geometry import (ambient_exposure, atom_color, atom_radius, bond_segments,
                       cylinder_template, icosphere)


# Set on the GUI thread after the first draw. Background parsers consult
# the hint without ever querying (or making current) a GL context.
capable = False


def supported() -> bool:
    global capable
    ctx = QOpenGLContext.currentContext()
    capable = bool(ctx and not ctx.isOpenGLES() and ctx.format().version() >= (3, 3)
                and not os.environ.get("OV_DISABLE_INSTANCING")
                and hasattr(ctx.extraFunctions(), "glDrawElementsInstanced"))
    return capable


@contextmanager
def instance_draw(context):
    """VisPy's GL2 facade lacks instancing on some Windows installations.

    Use Qt's current context just for this draw, restore the facade and all
    divisors before any other visual/canvas can draw with ordinary attributes.
    """
    names = ("glVertexAttribDivisor", "glDrawArraysInstanced", "glDrawElementsInstanced")
    if all(hasattr(gl, name) for name in names):
        yield
        return
    f = QOpenGLContext.currentContext().extraFunctions()
    touched = set()

    def divisor(loc, value):
        if value or loc in touched:
            f.glVertexAttribDivisor(loc, value)
            if value:
                touched.add(loc)
            else:
                touched.discard(loc)

    def draw(mode, first, count, instances):
        f.glDrawArraysInstanced(int(mode), int(first), int(count), int(instances))

    # Some Qt Python bindings incorrectly reject a zero element-buffer offset.
    # Resolve this core GL entry point from the current context, never across GPUs.
    address = QOpenGLContext.currentContext().getProcAddress(b"glDrawElementsInstanced")
    if not address:
        raise RuntimeError("No indexed instancing in the current GL context")
    prototype = getattr(ct, "WINFUNCTYPE", ct.CFUNCTYPE)(
        None, ct.c_uint, ct.c_int, ct.c_uint, ct.c_void_p, ct.c_int)
    elements = prototype(int(address))

    old = {name: getattr(gl, name, None) for name in names}
    gl.glVertexAttribDivisor = divisor
    gl.glDrawArraysInstanced = draw
    gl.glDrawElementsInstanced = elements
    try:
        yield
        context.flush_commands()
    finally:
        for name, fn in old.items():
            if fn is None:
                delattr(gl, name)
            else:
                setattr(gl, name, fn)
        for loc in touched:
            f.glVertexAttribDivisor(loc, 0)


_COMMON = """
attribute vec3 a_template;
attribute vec4 a_color_radius;
attribute vec3 a_pos;
attribute vec3 a_motion;
uniform float u_phase;
varying vec3 v_color;
"""

_SPHERE = _COMMON + """
void main() {
    vec3 center = a_pos + u_phase * a_motion;
    vec3 point = center + a_color_radius.w * a_template;
    $normal_out = a_template;
    gl_Position = $transform(vec4(point, 1.0));
    v_color = a_color_radius.xyz;
}
"""

# The publication presets bake a per-atom, per-template-vertex exposure.
# Sample the exact same float values as the ordinary mesh before interpolation.
_SHADED = _COMMON + """
attribute vec2 a_tile;
attribute float a_column;
uniform sampler2D u_exposure;
void main() {
    vec3 center = a_pos + u_phase * a_motion;
    vec3 point = center + a_color_radius.w * a_template;
    $normal_out = a_template;
    gl_Position = $transform(vec4(point, 1.0));
    v_color = a_color_radius.xyz * texture2D(u_exposure, a_tile + vec2(a_column, 0.)).r;
}
"""

# In orthographic projection a sphere covers a disk. Reconstruct the front
# hemisphere depth per fragment so cylinders and neighboring atoms intersect it.
_DISTANT = _COMMON + """
uniform float u_disk;
uniform vec3 u_right;
uniform vec3 u_up;
uniform vec3 u_out;
varying vec3 v_depth;
void main() {
    vec3 center = a_pos + u_phase * a_motion;
    float radius = a_color_radius.w;
    vec3 offset = u_disk > 0.5 ? a_template.x*u_right + a_template.y*u_up : a_template;
    $normal_out = offset;
    $disk_out = vec3(a_template.xy, u_disk);
    gl_Position = $transform(vec4(center + radius*offset, 1.0));
    vec4 front = $transform(vec4(center + radius*u_out, 1.0));
    v_depth = vec3(gl_Position.z, front.z, gl_Position.w);
    v_color = a_color_radius.xyz;
}
"""

_DISTANT_FRAGMENT = """
varying vec3 v_color;
varying vec3 v_depth;
void main() {
    gl_FragDepth = gl_FragCoord.z;
    if ($disk_in.z > 0.5) {
        float z2 = 1.0 - dot($disk_in.xy, $disk_in.xy);
        if (z2 < 0.0) discard;
        gl_FragDepth = 0.5 + 0.5*mix(v_depth.x, v_depth.y, sqrt(z2))/v_depth.z;
    }
    gl_FragColor = vec4(v_color, 1.);
}
"""

_QUAD = ([[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], [[0, 1, 2], [0, 2, 3]])


def detail_level(pixels, original, current, ortho, animated):
    """Use hysteresis around both switch points to avoid flicker on zoom."""
    if ortho and pixels < (5.0 if current == 0 else 3.5):
        return 0
    if not animated and pixels > (12 if current > original else 16):
        return max(2, original)
    return original


_CYLINDER = _COMMON + """
attribute vec3 a_end;
attribute vec3 a_end_motion;
attribute vec3 a_segment;
attribute vec2 a_trim;
void main() {
    vec3 origin = a_pos + u_phase * a_motion;
    vec3 delta = a_end + u_phase * a_end_motion - origin;
    float len = length(delta);
    vec3 axis = len > 0.000001 ? delta / len : vec3(1., 0., 0.);
    vec3 helper = abs(axis.z) > 0.9 ? vec3(1., 0., 0.) : vec3(0., 0., 1.);
    vec3 right = normalize(cross(axis, helper));
    vec3 up = cross(axis, right);
    vec2 trim = min(a_trim, vec2(len * .28));
    vec3 normal = a_template.x * right + a_template.y * up;
    float u = mix(a_segment.y, a_segment.z, a_template.z);
    float distance = u <= .5 ? trim.x + u*(len - 2.*trim.x)
                              : u*len - (2.*u - 1.)*trim.y;
    vec3 point = origin + distance * axis
                 + (normal + 2.4 * a_segment.x * right) * a_color_radius.w;
    $normal_out = normal;
    gl_Position = $transform(vec4(point, 1.0));
    v_color = a_color_radius.xyz;
}
"""

_FRAGMENT = """
varying vec3 v_color;
void main() {
    gl_FragColor = vec4(v_color, 1.);
}
"""


def _float(data):
    return np.ascontiguousarray(data, dtype=np.float32)


class TemplateVisual(Visual):
    def __init__(self, template, colors, radius, xyz, ends=None, segments=None, trims=None, *,
                 detail=None, exposure=None):
        vertex = _SPHERE if ends is None else _CYLINDER
        if exposure is not None:
            vertex = _SHADED
            detail = None  # Changing vertex count would invalidate the baked texture.
        super().__init__(vcode=_DISTANT if detail else vertex,
                         fcode=_DISTANT_FRAGMENT if detail else _FRAGMENT)
        self._exposure = None
        self._original_detail = self._detail = detail
        self._max_radius = float(np.max(radius))
        self._count = len(colors)
        self.shader_disk = None
        if detail:
            self.shader_disk = Varying("sphere_disk", "vec3")
            self.shared_program.vert["disk_out"] = self.shader_disk
            self.shared_program.frag["disk_in"] = self.shader_disk
            self.shared_program["u_disk"] = 0.
            for name, vec in zip(("u_right", "u_up", "u_out"), np.eye(3, dtype=np.float32)):
                self.shared_program[name] = vec
        self.shading_filter = None
        self.shader_normal = Varying("model_normal", "vec3")
        self.shared_program.vert["normal_out"] = self.shader_normal
        self._draw_mode = "triangles"
        self._ends = ends
        self.color_segments = (ends, segments[:,1] >= .5, None) if ends is not None else None
        self._motion_id = None
        v, f = template
        self.faces = len(f) * len(colors)
        self._template = gloo.VertexBuffer(_float(v))
        self.shared_program["a_template"] = self._template
        self._index_buffer = gloo.IndexBuffer(np.ascontiguousarray(f, dtype=np.uint16).ravel())
        if exposure is not None:
            self._bind_exposure(exposure, v, radius)
        sizes = np.broadcast_to(radius, (len(colors),))
        self._sizes = sizes.copy()
        self._color_buffer = self._bind("a_color_radius", np.column_stack((colors[:, :3], sizes)))
        self._last = [_float(self._points(xyz, i)).copy() for i in range(1 if ends is None else 2)]
        self._coords = [self._bind("a_pos", self._last[0])]
        self._deltas = [self._bind("a_motion", np.zeros((len(colors), 3), dtype=np.float32))]
        if ends is not None:
            self._bind("a_segment", segments)
            self._bind("a_trim", trims)
            self._coords.append(self._bind("a_end", self._last[1]))
            self._deltas.append(self._bind("a_end_motion", np.zeros((len(colors), 3), dtype=np.float32)))
        self.shared_program["u_phase"] = 0.
        self.set_gl_state("opaque", depth_test=True, depth_mask=True)

    def _bind_exposure(self, exposure, directions, radii):
        vertices = len(directions)
        # Pack multiple atoms per row so tall structures do not exceed the
        # maximum texture height. No instance/vertex ID intrinsics on GLSL 1.20.
        columns = min(self._count, max(1, 2048 // vertices))
        height = (self._count + columns - 1) // columns
        if height > 4096:
            raise ValueError("Exposure texture exceeds the portable size limit")
        width = columns * vertices
        data = np.ones((height, width), dtype=np.float32)
        data.ravel()[:exposure.size] = exposure
        texture = gloo.Texture2D(data, format="red", internalformat="r32f", interpolation="nearest")
        self.shared_program["u_exposure"] = texture
        self._exposure = (texture, directions, radii)
        rows, col = np.divmod(np.arange(self._count), columns)
        self._bind("a_tile", np.column_stack((col * vertices / width, (rows + .5) / height)))
        offsets = _float((np.arange(vertices) + .5) / width)
        self.shared_program["a_column"] = gloo.VertexBuffer(offsets)

    def refresh_exposure(self, xyz):
        """Trajectory geometry can change contacts even with identical bonds."""
        if self._exposure is None:
            return
        texture, directions, radii = self._exposure
        values = ambient_exposure(directions, xyz, radii)
        data = np.ones(texture.shape, np.float32)
        data.ravel()[:values.size] = values
        texture.set_data(data)

    def adapt(self, canvas):
        if not self._original_detail:
            return
        camera = canvas.view.camera
        size = canvas._vp_stack[-1][2:] if canvas._vp_stack else canvas.physical_size
        pixels = min(size) * self._max_radius / max(.001, camera.scale_factor)
        level = (self._original_detail if canvas._exporting_high_res else
                 detail_level(pixels, self._original_detail, self._detail,
                              camera.fov == 0, canvas._anim_mode))
        if level != self._detail:
            v, f = icosphere(level) if level else _QUAD
            self._template.set_data(_float(v), convert=False)
            self._index_buffer.set_data(np.ascontiguousarray(f, dtype=np.uint16).ravel())
            self.shared_program["u_disk"] = float(level == 0)
            self.faces = len(f) * self._count
            self._detail = level
            sticks = canvas._mesh_bonds
            canvas.face_count = self.faces + (sticks.faces if sticks is not None else 0)
        if not level:
            for name, vec in zip(("u_right", "u_up", "u_out"), screen_axes_world(canvas.view)):
                self.shared_program[name] = _float(vec)

    def _points(self, data, idx):
        return data if self._ends is None else data[self._ends[:, idx]]

    def set_colors(self, rgb):
        self._color_buffer.set_data(_float(np.column_stack((rgb, self._sizes))), convert=False)
        self.update()

    def _bind(self, name, values):
        buffer = gloo.VertexBuffer(_float(values), divisor=1)
        self.shared_program[name] = buffer
        return buffer

    @staticmethod
    def _prepare_transforms(view):
        view.view_program.vert["transform"] = view.transforms.get_transform()

    def update_coords(self, xyz, motion=None):
        # The origin and eigenvector are immutable for a given mode. Per-frame
        # transmission during single-mode playback is just the scalar amplitude.
        if motion is None:
            for idx, buf in enumerate(self._coords):
                current = _float(self._points(xyz, idx))
                # Snapshots also own the deferred GL uploads, including in-place edits.
                if self._motion_id is None:
                    changed = np.flatnonzero(np.any(self._last[idx] != current, axis=1))
                    if not len(changed):
                        continue
                    if len(changed) * 3 < len(current):
                        gaps = np.flatnonzero(np.diff(changed) > 1)
                        if len(gaps) < 8:
                            for run in np.split(changed, gaps + 1):
                                start, stop = int(run[0]), int(run[-1]) + 1
                                buf.set_subdata(current[start:stop], offset=start, copy=True, convert=False)
                            self._last[idx] = current.copy()
                            continue
                self._last[idx] = current.copy()
                buf.set_data(self._last[idx], convert=False)
            self._motion_id = None
            self.shared_program["u_phase"] = 0.
        else:
            base, delta, factor = motion
            if self._motion_id is None or self._motion_id[0] is not base or self._motion_id[1] is not delta:
                for idx, (pos, vec) in enumerate(zip(self._coords, self._deltas)):
                    pos.set_data(_float(self._points(base, idx)), convert=False)
                    vec.set_data(_float(self._points(delta, idx)), convert=False)
                self._motion_id = (base, delta)
            self.shared_program["u_phase"] = float(factor)
        self.update()


Template = create_visual_node(TemplateVisual)


def build_instances(canvas, subdiv, radial, bonds, orders, exposure=None):
    app, syms, xyz = canvas.appearance, canvas.symbols, canvas.coords
    plan = getattr(canvas,"_display_plan",None)
    colors = plan.rgb if plan is not None else canvas._attr_colors
    if colors is None:
        palette = {s: atom_color(s, app["scheme"], tuple(app["mono_color"]),
                                 color_overrides=app.get("color_overrides")) for s in set(syms)}
        colors = [palette[s] for s in syms]
    colors = _float(colors)[:, :3]
    radii = np.array([atom_radius(s) for s in syms])
    template = icosphere(subdiv)
    sizes = _float(radii * float(app["atom_scale"]) if plan is None else plan.radii)
    if app["publication"]:
        if exposure is None or exposure.size != len(template[0]) * len(syms):
            exposure = ambient_exposure(template[0], xyz, sizes)
    else:
        exposure = None
    atoms = Template(template, colors, sizes, xyz, exposure=exposure,
                     detail=subdiv if canvas._view_detail else None)
    sticks = None
    if bonds:
        ends, parent, segments = bond_segments(bonds, orders)
        pairs = ends[parent]
        color_index = np.where(segments[:, 1] >= .5, pairs[:, 1], pairs[:, 0])
        stick_colors = colors[color_index]
        if canvas._attr_colors is None and app["bond_color"] is not None:
            stick_colors[:] = app["bond_color"][:3]
        widths=app["bond_radius"]
        if plan is not None:
            widths=plan.widths[parent]
            radii=np.minimum(radii,plan.radii)
            stick_colors=plan.sticks(pairs,segments[:,1]>=.5)
        sticks = Template(cylinder_template(radial), stick_colors, widths, xyz,
                          pairs, segments, radii[pairs] * .42)
    for item, spec in ((atoms, 1.), (sticks, .45)):
        if item is not None:
            canvas._set_light(item, .45, .55, spec)
            item.visible = bool(getattr(canvas, "_atoms_visible", True))
            item.order = 1
            canvas.view.add(item)
    return atoms, sticks
