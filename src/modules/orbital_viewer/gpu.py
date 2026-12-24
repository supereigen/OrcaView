"""Optional tiled OpenCL evaluator and active-cell marching cubes.

OpenCL is opt-in for single orbitals, batches and isosurfaces. CPU paths are the
reference for devices without a verified backend, unusual grids or high l.
"""
from __future__ import annotations

import os
from functools import lru_cache
from threading import Lock

import numpy as np

from core.cancellation import checkpoint
from vendor.orcaview.device_budget import scratch
from vendor.orcaview.iso_native import _pack_shell_tasks
from vendor.orcaview.opencl import Compute, Unavailable

_SOURCE = """
inline int inside(__global const int* b, int i, int j, int k) {
    return i>=b[0] && i<b[1] && j>=b[2] && j<b[3] && k>=b[4] && k<b[5];
}

__kernel void gto(int offset, int ny, int nz, int ns, int nm, int stride,
    __global const float *ax, __global const float *ay, __global const float *az,
    __global const int *levels, __global const float *center,
    __global const int *limits, __global const int *start,
    __global const float *coeff, __global const float *alpha,
    __global const float *gain, __global const int *boxes, __global float *out) {
    int p = get_global_id(0), k = p % nz, j = (p/nz) % ny, i = offset + p/(ny*nz);
    float sums[8] = {0};
    for (int s=0; s<ns; ++s) {
        if (!inside(limits+6*s, i,j,k)) continue;
        float x = ax[i]-center[3*s], y = ay[j]-center[3*s+1], z = az[k]-center[3*s+2];
        float x2=x*x, y2=y*y, z2=z*z, r2=x2+y2+z2;
        float radial = 0;
        for (int q=start[s]; q<start[s+1]; ++q) {
            if (inside(boxes+6*q, i,j,k)) radial += gain[q] * exp(-alpha[q]*r2);
        }
        for (int m=0; m<nm; ++m) {
            __global const float *c=coeff+stride*(nm*s+m);
            float v;
            switch (levels[s]) {
                case 0: v=c[0]; break;
                case 1: v=c[0]*x+c[1]*y+c[2]*z; break;
                case 2: v=c[0]*x2+c[1]*y2+c[2]*z2+c[3]*x*y+c[4]*x*z+c[5]*y*z; break;
                case 3: v=c[0]*x*x2+c[1]*y*y2+c[2]*z*z2+c[3]*x2*y+c[4]*x2*z+
                    c[5]*x*y2+c[6]*y2*z+c[7]*x*z2+c[8]*y*z2+c[9]*x*y*z; break;
                case 4: v=c[0]*x2*x2 + c[1]*y2*y2 + c[2]*z2*z2 + c[3]*x2*x*y +
                    c[4]*x2*x*z + c[5]*y2*y*x + c[6]*y2*y*z + c[7]*z2*z*x +
                    c[8]*z2*z*y + c[9]*x2*y2 + c[10]*x2*z2 + c[11]*y2*z2 +
                    x*y*z*(c[12]*x + c[13]*y + c[14]*z); break;
                default: v=0.f;
            }
            sums[m] += radial*v;
        }
    }
    for (int m=0; m<nm; ++m) out[m*get_global_size(0)+p] = sums[m];
}

__kernel void active(int nx, int ny, int nz, float level, int capacity,
                     __global const float *field, __global int *count, __global int2 *cells) {
    int id=get_global_id(0), z=id%(nz-1), y=(id/(nz-1))%(ny-1), x=id/((nz-1)*(ny-1));
    int origin=(x*ny+y)*nz+z;
    int pos=0, neg=0;
    for(int a=0; a<2; ++a) for(int b=0; b<2; ++b) for(int c=0; c<2; ++c) {
        float value=field[origin+a*ny*nz+b*nz+c];
        int bit=1<<(a-2*b*a+3*b+4*c);
        if(value<level) pos|=bit;
        if(-value<level) neg|=bit;
    }
    if ((pos>0 && pos<255) || (neg>0 && neg<255)) {
        int idx=atomic_inc((volatile __global int *)count);
        if(idx<capacity) cells[idx]=(int2)(origin,pos|(neg<<8));
    }
}

inline float derivative(__global const float *f, int p, int n, int stride) {
    int i=(p/stride)%n;
    if(i==0) return f[p+stride]-f[p];
    if(i==n-1) return f[p]-f[p-stride];
    return .5f*(f[p+stride]-f[p-stride]);
}

__kernel void interpolate(int nx, int ny, int nz, float level,
                          __global const float *field, __global const int *keys,
                          __global float *points, __global float *normals) {
    int id=get_global_id(0), key=keys[id], p=key/3, axis=key%3;
    int size[3]={nx,ny,nz}, step[3]={ny*nz,nz,1};
    int q=p+step[axis];
    float t=clamp((level-field[p])/(field[q]-field[p]),0.f,1.f);
    float sign=level>0.f ? -1.f : 1.f;
    for(int a=0; a<3; ++a) {
        points[3*id+a]=(p/step[a])%size[a]+(a==axis ? t : 0.f);
        normals[3*id+a]=sign*mix(derivative(field,p,size[a],step[a]),
                                  derivative(field,q,size[a],step[a]),t);
    }
}
"""

_backend = None
_lock = Lock()


@lru_cache(maxsize=1)
def _session_option():
    from core import settings
    return settings.get("orbital_gpu", False) is True


def enabled():
    mode = os.environ.get("OV_ORBITAL_GPU")
    return _session_option() if mode is None else mode == "1"


def _device():
    global _backend
    with _lock:
        if _backend is False:
            raise Unavailable("OpenCL disabled after initialization failure")
        if _backend is None:
            try:
                _backend = Compute(_SOURCE)
            except (AttributeError, OSError, ValueError, Unavailable):
                _backend = False
                raise Unavailable("OpenCL GPU not available") from None
        return _backend


def _run_grid(axes, tasks, shape, n_mo):
    if not 1 <= n_mo <= 8 or not tasks:
        return None
    packed = _pack_shell_tasks(tasks, n_mo)
    if packed is None:
        return None
    device = _device()
    nx, ny, nz = shape
    # Subtract a common origin in double precision before converting to floats.
    offset = np.array([a[len(a)//2] for a in axes])
    relative = [np.ascontiguousarray(a - offset[i], dtype=np.float32) for i, a in enumerate(axes)]
    levels, centers, *rest = packed
    data = [*relative, levels, np.ascontiguousarray(centers - offset, dtype=np.float32), *rest]
    room = min(48 << 20, min(device.budget, scratch.available) - sum(a.nbytes for a in data))
    width = min(room // (ny * nz * n_mo * 4), max(1, 120_000_000 // (len(tasks) * ny * nz)))
    if width < 1 or ny * nz * len(tasks) > 500_000_000:
        return None
    shape4 = (n_mo, nx, ny, nz)
    result = np.empty(shape4, np.float32)
    for start in range(0, nx, width):
        checkpoint()
        dx = min(width, nx-start)
        out = np.zeros((n_mo, dx, ny, nz), np.float32)
        device.run("gto", dx*ny*nz, [start, ny, nz, len(tasks), n_mo, packed[4].shape[-1], *data], [out])
        if not np.isfinite(out).all():
            raise Unavailable("Non-finite orbital grid")
        result[:, start:start+dx] = out
    return result


def evaluate(axes, tasks, shape, n_mo):
    if not enabled():
        return None
    try:
        return _run_grid(axes, tasks, shape, n_mo)
    except (OSError, ValueError, MemoryError, Unavailable):
        return None


def _mesh(device, values, grid, cells, sign, level):
    # Use VisPy's own marching-cubes table, matching the CPU fallback's
    # corner order. Compact edges on the host to share vertices across cells.
    from vispy.geometry.isosurface import _get_data_cache
    tables, _, _, counts = _get_data_cache()
    nx, ny, nz = values.shape
    cases = (cells[:, 1] >> (0 if sign == 1 else 8)) & 255
    strides = np.array([ny*nz*3, nz*3, 3, 1], dtype=np.int32)
    faces = []
    for n in range(1, 6):
        mask = counts[cases] == n
        if mask.any():
            keys = tables[n][cases[mask]].astype(np.int32) @ strides
            faces.append((keys + cells[mask, 0, None, None]*3).reshape(-1, 3))
    if not faces:
        return None
    keys, indices = np.unique(np.concatenate(faces), return_inverse=True)
    base, axis = keys // 3, keys % 3
    stride = strides[axis] // 3
    if (keys.min() < 0 or ((base // stride) % np.asarray(values.shape)[axis]
                           >= np.asarray(values.shape)[axis]-1).any()
            or (base + stride).max() >= values.size):
        raise Unavailable("Invalid isosurface edge")
    points = np.zeros((len(keys), 3), np.float32)
    normals = np.zeros_like(points)
    device.run("interpolate", len(keys), [nx, ny, nz, float(sign*level), values, keys],
               [points, normals])
    norms = np.linalg.norm(normals, axis=1)
    if not np.isfinite(points).all() or not np.isfinite(norms).all() or (norms < 1e-15).any():
        raise Unavailable("Degenerate level set")
    normals /= norms[:, None]
    vertices = np.asarray(grid.world(points), np.float32)
    faces = np.asarray(indices.reshape(-1, 3), dtype=np.uint32)
    tri = vertices[faces]
    if np.einsum("ij,ij->", np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0]),
                 normals[faces[:, 0]]) < 0:
        faces = faces[:, [0, 2, 1]]
    return dict(vertices=vertices, faces=faces, sign=sign, vert_normals=normals)


def surfaces(field, grid, level):
    if not enabled() or getattr(grid, "axes", None) is not None:
        return None
    values = np.ascontiguousarray(field, dtype=np.float32)
    if min(values.shape) < 2 or values.size > 100_000_000 or values.shape != tuple(grid.shape):
        return None
    try:
        device = _device()
        nx, ny, nz = values.shape
        n = (nx-1)*(ny-1)*(nz-1)
        cap = min(n, max(32768, min(1_000_000, n//8)))
        count = np.zeros(1, np.int32)
        cells = np.zeros((cap, 2), np.int32)
        device.run("active", n, [nx, ny, nz, float(level), cap, values], [count, cells])
        if not 0 <= count[0] <= cap:
            return None
        active = cells[:count[0]]
        if active.size and (active[:, 0].min() < 0 or active[:, 0].max() >= values.size):
            return None
        active = active[np.argsort(active[:, 0])]
        return [part for sign in (1, -1)
                if (part := _mesh(device, values, grid, active, sign, level)) is not None]
    except (OSError, ImportError, IndexError, ValueError, MemoryError, Unavailable):
        return None
